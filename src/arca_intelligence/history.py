"""Historical market replay for the Trading Desk: admitted bar datasets, causal frames, data quality and context.

Read-only. A reader of admitted evidence, not an engine: no signal, decision, trade or statistic is produced here.
- **Datasets:** only admitted bar datasets with a registry admission and a matching hash. Spot XAUUSD (Massive FX
  sample), and GC and MGC 2018-07..2024-10 (Databento).
- **Guards:** every session is checked against the protected windows, and no quarantined path is read.
- **Causal frames:** a bar is returned only once it has closed at the cursor. Context is the latest CFTC
  positioning and Treasury curve whose conservative knowledge time is at or before the cursor.
- **Capabilities:** each frame carries what the source has and lacks (exchange volume, quotes, spread, depth), so
  the desk never shows a figure the source does not contain.
- **Cache:** Databento snapshots (millions of rows) are split once into per-session files under
  `data/cache/replay_history/`, after the snapshot's sha256 is checked against its registry admission. The cache
  is derived and disposable.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.data_acquisition import capabilities as caps
from src.data_acquisition import core, protected

ROOT = core.ROOT
ET = ZoneInfo("America/New_York")
CACHE = ROOT / "data/cache/replay_history"
HIST = core.DATA_ROOT
EVID = ROOT / "reports/futures/claude_research"
FX_DENSE_FROM = "2025-08-18"
# Owner decision 2026-11-10, registry GOLD-DATABENTO-HIST-2018-2024-REDESIGNATION-1
REUSE_ROLE = "DEVELOPMENT_REUSED_WITH_DISCLOSURE"
REUSE_USE = ("Development data for new hypotheses unrelated to G1-G6, G3-QUIET and F1 (GOLD-DATABENTO-HIST-2018-2024-REDESIGNATION-1). "
             "Used before as G3-QUIET v2 validation, so every result must disclose that; never unseen or validation evidence")                                     # first spot session after Massive's sparse-quote period
DATASETS = {
    "XAUUSD-MASSIVE-FX": {
        "instrument": "XAUUSD", "label": "Spot gold XAUUSD (Massive FX, indicative quote bars)",
        "admission": None, "kind": "fx",                     # read from ADMISSION.json (versions grow with registered plans)
        "derived": HIST / "massive_fx/XAUUSD/derived/XAUUSD_1m.csv.gz",
        "validation": HIST / "massive_fx/XAUUSD/VALIDATION.json",
        "capabilities": caps.SPOT_INDICATIVE, "tick": 0.01, "role": "EXPLORATORY_SPOT_INDICATIVE",
        "research_use": "Exploratory spot-gold history: replay and data study only. Not futures, not evaluation evidence"},
    "GC-DATABENTO-HIST": {
        "instrument": "GC", "label": "COMEX Gold GC front contract (Databento, 2018-07..2024-10)",
        "admission": "GOLD-GC-HIST-ADMISSION-v1-history", "kind": "snapshot",
        "sessions_table": EVID / "gold_gc_hist_v1/admission_sessions_history_v1.csv",
        "capabilities": caps.FUTURES_TRADE_BARS, "tick": 0.10, "role": REUSE_ROLE, "research_use": REUSE_USE},
    "MGC-DATABENTO-HIST": {
        "instrument": "MGC", "label": "Micro Gold MGC front contract (Databento, 2018-07..2024-10)",
        "admission": "GOLD-MGC-HIST-ADMISSION-v2-history", "kind": "snapshot",
        "sessions_table": EVID / "gold_mgc_hist_v1/admission_sessions_history_v2.csv",
        "capabilities": caps.FUTURES_TRADE_BARS, "tick": 0.10, "role": REUSE_ROLE, "research_use": REUSE_USE},
}
CONTEXT = {"cot": HIST / "cftc_cot/COT-GC/derived/legacy_fo.csv.gz",
           "ust10": HIST / "us_treasury/UST-PAR-NOMINAL/derived/UST-PAR-NOMINAL.csv.gz",
           "real10": HIST / "us_treasury/UST-PAR-REAL/derived/UST-PAR-REAL.csv.gz"}
_lock = threading.Lock()


class HistoryRefused(ValueError):
    """The request names an unknown dataset or session, or would touch protected or quarantined data."""


def _wall(ms: int) -> int:
    local = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).replace(tzinfo=None)
    return int((local - datetime(1970, 1, 1)).total_seconds())


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


@lru_cache(maxsize=None)
def _admission(name: str) -> dict:
    from src.research.experiment_registry import read_registry
    rows = [r for r in read_registry() if r.get("event_type") == "dataset_admission" and r.get("name") == name]
    if len(rows) != 1:
        raise HistoryRefused(f"{name}: no unique registry admission")
    return rows[0]["payload"]


def _spec(dataset: str) -> dict:
    if dataset not in DATASETS:
        raise HistoryRefused(f"unknown dataset {dataset}")
    spec = DATASETS[dataset]
    if spec["kind"] == "fx" and spec["admission"] is None:
        path = spec["derived"].parent.parent / "ADMISSION.json"
        spec = {**spec, "admission": json.loads(path.read_text())["id"] if path.exists() else "UNADMITTED"}
    return spec


def _guard(spec: dict, session: str) -> None:
    for path in (spec.get("derived"), spec.get("sessions_table")):
        if path is not None:
            core.assert_not_quarantined(path)
    try:
        protected.assert_permitted(spec["instrument"], datetime.fromisoformat(session).date(),
                                   datetime.fromisoformat(session).date())
    except protected.ProtectedWindow as exc:
        raise HistoryRefused(str(exc)) from exc


@lru_cache(maxsize=None)
def _fx_rows() -> dict[str, list[dict]]:
    spec = DATASETS["XAUUSD-MASSIVE-FX"]
    adm = json.loads((spec["derived"].parent.parent / "ADMISSION.json").read_text())
    name = "derived/XAUUSD_1m.csv.gz"
    if _sha(spec["derived"]) != adm["derived"][name]["sha256"]:
        raise HistoryRefused("the XAUUSD derived table does not match its admission")
    out: dict[str, list[dict]] = {}
    with gzip.open(spec["derived"], "rt") as f:
        for r in csv.DictReader(f):
            out.setdefault(r["session"], []).append(
                {"start_ms": int(r["ts_ms"]), "open": float(r["open"]), "high": float(r["high"]),
                 "low": float(r["low"]), "close": float(r["close"]), "volume": 0.0, "session": r["session"],
                 "quote_count": int(r["quote_count_n"] or 0)})
    return out


def _snapshot_cache(dataset: str) -> Path:
    """Split the admitted snapshot once into per-session files, after checking its registry hash."""
    spec = _spec(dataset)
    folder = CACHE / dataset
    manifest = folder / "MANIFEST.json"
    adm = _admission(spec["admission"])
    if manifest.exists() and json.loads(manifest.read_text()).get("snapshot_sha256") == adm["snapshot_sha256"]:
        return folder
    with _lock:
        if manifest.exists() and json.loads(manifest.read_text()).get("snapshot_sha256") == adm["snapshot_sha256"]:
            return folder
        snap = ROOT / adm["snapshot"]
        core.assert_not_quarantined(snap)
        if _sha(snap) != adm["snapshot_sha256"]:
            raise HistoryRefused(f"{dataset}: snapshot does not match its admission hash")
        folder.mkdir(parents=True, exist_ok=True)
        current, rows, count = None, [], 0

        def flush():
            if current is not None:
                tmp = folder / f".{current}.json.tmp"
                tmp.write_text(json.dumps(rows))
                tmp.replace(folder / f"{current}.json")
        with gzip.open(snap, "rt") as f:
            for r in csv.DictReader(f):
                if r["session"] != current:
                    flush()
                    current, rows = r["session"], []
                rows.append([int(r["ts_ns"]) // 1_000_000, r["contract"], float(r["open"]), float(r["high"]),
                             float(r["low"]), float(r["close"]), float(r["volume"])])
                count += 1
        flush()
        manifest.write_text(json.dumps({"dataset": dataset, "admission": spec["admission"], "snapshot": adm["snapshot"],
                                        "snapshot_sha256": adm["snapshot_sha256"], "rows": count,
                                        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
    return folder


def _snapshot_rows(dataset: str, session: str) -> list[dict]:
    path = _snapshot_cache(dataset) / f"{session}.json"
    if not path.exists():
        raise HistoryRefused(f"{session} is not a session of {dataset}")
    return [{"start_ms": t, "contract": c, "open": o, "high": h, "low": lo, "close": cl, "volume": v, "session": session}
            for t, c, o, h, lo, cl, v in json.loads(path.read_text())]


@lru_cache(maxsize=None)
def _sessions_table(dataset: str) -> list[dict]:
    spec = _spec(dataset)
    if spec["kind"] == "fx":
        val = json.loads(spec["validation"].read_text())
        return [{"session": s, "minutes": v["bars"], "possible_minutes": v["possible"], "longest_gap_minutes": v["longest_gap_min"],
                 "first_et": v["first_et"], "last_et": v["last_et"], "contract": "C:XAUUSD",
                 # the provider's gold quotes were sparse until 2025-08-15: about 9% of minutes unchanged and one-minute
                 # moves partly a minute behind MGC (COMPARISON_MGC.json); from 2025-08-18 the feed is dense
                 "partition": "exploratory, sparse quotes" if s < FX_DENSE_FROM else "exploratory",
                 "roll_event": False, "early_close": v["bars"] < 1300} for s, v in sorted(val["sessions"].items()) if v["bars"]]
    with open(spec["sessions_table"]) as f:
        return [{"session": r["session"], "minutes": int(r["minutes"]), "possible_minutes": int(r["possible_minutes"]),
                 "longest_gap_minutes": int(r["longest_gap_minutes"]), "partition": r["partition"], "contract": r["contract"],
                 "roll_event": r["roll_event"] == "True", "early_close": r["early_close"] == "True"}
                for r in csv.DictReader(f)]


def datasets() -> dict[str, Any]:
    out = []
    for key in DATASETS:
        spec = _spec(key)
        try:
            adm = _admission(spec["admission"])
            table = _sessions_table(key)
        except (HistoryRefused, OSError, ValueError) as exc:
            out.append({"id": key, "label": spec["label"], "available": False, "reason": str(exc)})
            continue
        out.append({"id": key, "label": spec["label"], "instrument": spec["instrument"], "available": True,
                    "admission": spec["admission"], "role": spec["role"], "research_use": spec["research_use"],
                    "sessions": len(table), "first": table[0]["session"], "last": table[-1]["session"],
                    "capabilities": spec["capabilities"], "supported_uses": caps.supported_uses(spec["capabilities"]),
                    "sha256": adm.get("snapshot_sha256") or adm.get("raw_receipts_digest")})
    return {"datasets": out, "label": "EXPLORATORY HISTORY",
            "rule": "Viewing history is not evidence. Every research use needs its own registered study."}


def sessions(dataset: str) -> dict[str, Any]:
    _spec(dataset)
    return {"dataset": dataset, "sessions": _sessions_table(dataset)}


@lru_cache(maxsize=None)
def _context_rows(name: str) -> list[tuple[datetime, dict]]:
    """(knowledge time, row), sorted. Rows without a conservative knowledge time are never served."""
    path = CONTEXT[name]
    core.assert_not_quarantined(path)
    with gzip.open(path, "rt") as f:
        rows = [(datetime.fromisoformat(r["available_conservative_et"]), r) for r in csv.DictReader(f)
                if r.get("available_conservative_et")]
    return sorted(rows, key=lambda x: x[0])


def _latest(name: str, cut: datetime, field: str | None = None) -> dict | None:
    best = None
    for known, r in _context_rows(name):
        if known > cut:
            break
        if field is None or r.get(field):
            best = r
    return best


def context_at(cursor_ms: int) -> list[dict]:
    """The newest context figures public at the cursor, using each row's conservative knowledge time."""
    cut = datetime.fromtimestamp(cursor_ms / 1000, timezone.utc)
    out = []
    r = _latest("cot", cut)
    if r:
        net = int(float(r["noncomm_positions_long_all"])) - int(float(r["noncomm_positions_short_all"]))
        out.append({"source": "CFTC COT, COMEX gold (legacy)", "as_of": r["as_of"], "known_from": r["available_conservative_et"],
                    "values": {"open_interest": int(float(r["open_interest_all"])), "non_commercial_net": net},
                    "admission": "DATA-CFTC_COT-COT-GC-v1"})
    for name, field, label, adm in (("ust10", "BC_10YEAR", "US Treasury 10-year nominal par yield", "DATA-US_TREASURY-UST-PAR-NOMINAL-v1"),
                                     ("real10", "TC_10YEAR", "US Treasury 10-year real par yield", "DATA-US_TREASURY-UST-PAR-REAL-v1")):
        r = _latest(name, cut, field)
        if r:
            out.append({"source": label, "as_of": r["date"], "known_from": r["available_conservative_et"],
                        "values": {"yield_pct": float(r[field])}, "admission": adm})
    return out


def frame(dataset: str, session: str, cursor_ms: int | None = None) -> dict[str, Any]:
    spec = _spec(dataset)
    _guard(spec, session)
    minutes = _fx_rows().get(session, []) if spec["kind"] == "fx" else _snapshot_rows(dataset, session)
    if not minutes:
        raise HistoryRefused(f"{session} is not a session of {dataset}")
    caps.require(spec["capabilities"], "bar_replay")
    open_ms, close_ms = minutes[0]["start_ms"], minutes[-1]["start_ms"] + 60_000
    cursor = open_ms if cursor_ms is None else max(open_ms, min(int(cursor_ms), close_ms))
    visible = [m for m in minutes if m["start_ms"] + 60_000 <= cursor]            # causal: closed bars only
    gaps = [{"after_wall": _wall(a["start_ms"]), "missing_minutes": (b["start_ms"] - a["start_ms"]) // 60_000 - 1}
            for a, b in zip(visible, visible[1:]) if b["start_ms"] - a["start_ms"] > 60_000]
    quality = next(q for q in _sessions_table(dataset) if q["session"] == session)
    volume_note = ("exchange-traded volume of the front contract" if spec["capabilities"]["exchange_volume"] else
                   "not in source: the provider's v and n count quotes, not trades; shown as none")
    adm = _admission(spec["admission"])
    return {"dataset": dataset, "label": spec["label"], "instrument": spec["instrument"], "role": spec["role"],
            "research_use": spec["research_use"], "banner": "EXPLORATORY HISTORY · NOT EVALUATION EVIDENCE",
            "session": session, "quality": quality, "cursor_ms": cursor, "cursor_wall": _wall(cursor),
            "open_ms": open_ms, "close_ms": close_ms, "progress": {"minute": len(visible), "total": len(minutes)},
            "done": cursor >= close_ms,
            "bars": [{"time": _wall(m["start_ms"]), "open": m["open"], "high": m["high"], "low": m["low"],
                      "close": m["close"], "volume": m["volume"], "session": session} for m in visible],
            "contract": visible[-1].get("contract") if visible and "contract" in visible[-1] else
                        ("C:XAUUSD" if spec["kind"] == "fx" else None),
            "gaps": gaps, "volume": {"available": spec["capabilities"]["exchange_volume"], "note": volume_note},
            "spread": {"available": False, "note": (
                "not in source: the bars are built from quotes, but the bid and ask prices are not delivered, so no "
                "spread can be shown" if spec["kind"] == "fx" else
                "not in source: exchange trade bars without bid/ask quotes, so no spread can be shown")},
            "capabilities": spec["capabilities"], "supported_uses": caps.supported_uses(spec["capabilities"]),
            "context": context_at(cursor),
            "provenance": {"admission": spec["admission"],
                           "sha256": adm.get("snapshot_sha256") or adm.get("raw_receipts_digest"),
                           "source_file": adm.get("snapshot") or _rel(spec["derived"])}}


def _rel(path: Path) -> str:
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)
