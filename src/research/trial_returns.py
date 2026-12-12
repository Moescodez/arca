"""B1: trial-returns store. Each trial's per-trade net R, kept on a common daily calendar (read-only research tooling).

- Store: `reports/research/trial_returns_v1/`.
  - `series/<series_sha>.json` holds one series.
  - `index.json` maps every source (file + JSON path) to its series.
- Identical ledgers saved in several files map to one series. A series is the sorted list of (session date, net R).
- New trials call `add_trial()` with their saved trades.
- `backfill()` scans saved reports for trade lists that carry a date and a net-R field. Trades without an R value are
  never converted from dollars, because the risk unit would be a guess.
- Excluded paths: `reports/futures/prospective` (forward data and status files may hold secrets) and the store itself.
- Nothing here writes to the registry or reads market data.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "reports/research/trial_returns_v1"
R_KEYS = ("net_r", "net_R", "r_multiple", "pnl_r", "net_r_multiple")
DATE_KEYS = ("session", "session_end_date", "trade_date", "date", "day")
EXCLUDE_PARTS = ("reports/futures/prospective", "reports/research/trial_returns_v1")
MAX_FILE_BYTES = 60_000_000


def _date(v) -> Optional[str]:
    if not isinstance(v, str) or len(v) < 10:
        return None
    d = v[:10]
    return d if d[4] == "-" and d[7] == "-" and d[:4].isdigit() else None


def _r(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def rows_to_series(rows: Sequence[dict]) -> Optional[List[Tuple[str, float]]]:
    """(date, R) per trade, or None when the list is not a trade ledger in R."""
    if not rows or not isinstance(rows[0], dict):
        return None
    rk = next((k for k in R_KEYS if k in rows[0]), None)
    dk = next((k for k in DATE_KEYS if k in rows[0]), None)
    if rk is None or dk is None:
        return None
    out = []
    for r in rows:
        if not isinstance(r, dict):
            return None
        d, x = _date(r.get(dk)), _r(r.get(rk))
        if d is None:
            return None
        if x is not None:
            out.append((d, x))
    return sorted(out) if out else None


def find_ledgers(obj, path: str = "") -> Iterator[Tuple[str, List[Tuple[str, float]]]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from find_ledgers(v, f"{path}.{k}")
    elif isinstance(obj, list) and obj:
        s = rows_to_series(obj) if isinstance(obj[0], dict) else None
        if s:
            yield path or ".", s
        elif isinstance(obj[0], (dict, list)):
            for i, v in enumerate(obj[:2000]):
                if isinstance(v, (dict, list)):
                    yield from find_ledgers(v, f"{path}[{i}]")


def series_sha(series: Sequence[Tuple[str, float]]) -> str:
    return hashlib.sha256(json.dumps([[d, round(x, 10)] for d, x in series]).encode()).hexdigest()


def family_of(rel: str) -> str:
    """Folder-based family guess: the first two folders below reports/<area>/, or the study folder."""
    parts = Path(rel).parts
    if len(parts) >= 4 and parts[0] == "reports":
        return "/".join(parts[1:4]) if parts[1] == "futures" else "/".join(parts[1:3])
    return str(Path(rel).parent)


def _candidate_files(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, ROOT)
        if any(rel.startswith(x) for x in EXCLUDE_PARTS):
            dirnames[:] = []
            continue
        for f in filenames:
            if f.endswith(".json") or f.endswith(".csv"):
                p = Path(dirpath) / f
                try:
                    if p.stat().st_size <= MAX_FILE_BYTES:
                        yield p
                except OSError:
                    continue


def _quick_has_r(p: Path) -> bool:
    try:
        with p.open("rb") as fh:
            blob = fh.read()
    except OSError:
        return False
    if p.suffix == ".csv":
        head = blob.split(b"\n", 1)[0].decode("utf-8", "replace").split(",")
        return any(k in head for k in R_KEYS)
    return any(f'"{k}"'.encode() in blob for k in R_KEYS)


def csv_series(p: Path) -> Optional[List[Tuple[str, float]]]:
    import csv
    with p.open(newline="") as fh:
        reader = csv.DictReader(fh)
        cols = reader.fieldnames or []
        rk = next((k for k in R_KEYS if k in cols), None)
        dk = next((k for k in DATE_KEYS if k in cols), None)
        if rk is None or dk is None:
            return None
        out = []
        for row in reader:
            d = _date(row.get(dk))
            try:
                x = float(row.get(rk))
            except (TypeError, ValueError):
                continue
            if d is None:
                return None
            if math.isfinite(x):
                out.append((d, x))
    return sorted(out) if out else None


def backfill(root: Path = ROOT / "reports", store: Path = STORE) -> Dict:
    """Scan saved reports and (re)write the store. Returns a summary with counts and the files skipped."""
    (store / "series").mkdir(parents=True, exist_ok=True)
    index, skipped, seen = [], [], set()
    for p in _candidate_files(root):
        if not _quick_has_r(p):
            continue
        rel = os.path.relpath(p, ROOT)
        if p.suffix == ".csv":
            try:
                cs = csv_series(p)
            except (OSError, UnicodeDecodeError, ValueError):
                cs = None
            found = [(".csv", cs)] if cs else []
        else:
            try:
                obj = json.loads(p.read_text())
            except (OSError, ValueError):
                skipped.append({"file": rel, "reason": "unreadable_json"})
                continue
            found = list(find_ledgers(obj))
        if not found:
            skipped.append({"file": rel, "reason": "r_key_without_dated_trade_list"})
            continue
        fsha = hashlib.sha256(p.read_bytes()).hexdigest()
        for jpath, s in found:
            sha = series_sha(s)
            if sha not in seen:
                (store / "series" / f"{sha}.json").write_text(json.dumps({"series_sha256": sha, "trades": s}))
                seen.add(sha)
            index.append({"source": rel, "json_path": jpath, "source_sha256": fsha, "family": family_of(rel),
                          "series_sha256": sha, "trades": len(s), "first": s[0][0], "last": s[-1][0]})
    summary = {"sources": len(index), "unique_series": len(seen), "files_with_r_key_skipped": len(skipped),
               "families": len({e["family"] for e in index})}
    (store / "index.json").write_text(json.dumps({"summary": summary, "entries": index, "skipped": skipped}, indent=1))
    return summary


def add_trial(key: str, family: str, trades: Sequence[Tuple[str, float]], source: str, store: Path = STORE) -> str:
    """Save a new trial's per-trade R (date, R). Idempotent on content."""
    s = sorted((_date(d), float(x)) for d, x in trades)
    if any(d is None or not math.isfinite(x) for d, x in s):
        raise ValueError("every trade needs an ISO date and a finite R")
    sha = series_sha(s)
    (store / "series").mkdir(parents=True, exist_ok=True)
    (store / "series" / f"{sha}.json").write_text(json.dumps({"series_sha256": sha, "trades": s}))
    idx_path = store / "index.json"
    idx = json.loads(idx_path.read_text()) if idx_path.exists() else {"summary": {}, "entries": [], "skipped": []}
    if not any(e.get("trial_key") == key and e["series_sha256"] == sha for e in idx["entries"]):
        idx["entries"].append({"trial_key": key, "source": source, "json_path": None, "family": family, "series_sha256": sha,
                               "trades": len(s), "first": s[0][0] if s else None, "last": s[-1][0] if s else None})
        idx_path.write_text(json.dumps(idx, indent=1))
    return sha


def load_index(store: Path = STORE) -> Dict:
    return json.loads((store / "index.json").read_text())


def load_series(sha: str, store: Path = STORE) -> List[Tuple[str, float]]:
    return [tuple(x) for x in json.loads((store / "series" / f"{sha}.json").read_text())["trades"]]


def daily(series: Iterable[Tuple[str, float]]) -> Dict[str, float]:
    out: Dict[str, float] = defaultdict(float)
    for d, x in series:
        out[d] += x
    return dict(out)


def daily_matrix(shas: Sequence[str], store: Path = STORE):
    """(dates, matrix) of daily summed R; each trial is 0 on days inside its own active span with no trade, and NaN
    outside its span (it was not running then)."""
    import numpy as np
    per = [daily(load_series(s, store)) for s in shas]
    dates = sorted({d for p in per for d in p})
    pos = {d: i for i, d in enumerate(dates)}
    m = np.full((len(dates), len(shas)), np.nan)
    for j, p in enumerate(per):
        if not p:
            continue
        lo, hi = pos[min(p)], pos[max(p)]
        m[lo:hi + 1, j] = 0.0
        for d, x in p.items():
            m[pos[d], j] = x
    return dates, m
