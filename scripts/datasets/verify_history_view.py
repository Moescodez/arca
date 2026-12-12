#!/usr/bin/env python3
"""Independent check that the Trading Desk's History view shows exactly the admitted records, causally.

    .venv/bin/python scripts/datasets/verify_history_view.py

The script calls the same HTTP API the desk uses (/api/arca/v1/history/frame, through FastAPI's test client). It
compares every returned bar with the source, read by a separate path:
- Spot XAUUSD: the raw provider JSON files, re-hashed against their receipts. The derived table is not used.
- GC and MGC: the admitted snapshot, re-hashed against its registry admission and streamed afresh. The desk's
  per-session cache is not used.
Checks per session:
- at the close: every bar's time (ET wall clock), open, high, low, close and volume equal the source exactly;
- at a mid-session clock: only bars closed by then appear (causality), and the count matches the source;
- context: the CFTC and Treasury figures equal the latest rows public at the clock, recomputed from the derived
  tables with the same conservative knowledge rule;
- no field the source lacks: spot shows no volume, and nothing shows a spread.
Writes reports/arca_intelligence/history_view_verification.json. Exit 0 only if every check passes.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
ET = ZoneInfo("America/New_York")
OUT = ROOT / "reports/arca_intelligence/history_view_verification.json"


def wall(ms: int) -> int:
    local = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).replace(tzinfo=None)
    return int((local - datetime(1970, 1, 1)).total_seconds())


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def xau_source() -> dict[str, list[tuple]]:
    folder = ROOT / "data/historical/massive_fx/XAUUSD/raw"
    out = {}
    for rec_path in sorted(folder.glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        raw = (folder / f"{rec['key']}.json").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == rec["sha256"], rec["key"]
        out[rec["key"].split("_", 1)[1]] = [(r["t"], r["o"], r["h"], r["l"], r["c"], 0.0) for r in json.loads(raw).get("results") or []]
    return out


def snapshot_source(admission: str, wanted: set[str]) -> dict[str, list[tuple]]:
    from src.research.experiment_registry import read_registry
    adm = next(r for r in read_registry() if r.get("event_type") == "dataset_admission" and r.get("name") == admission)["payload"]
    snap = ROOT / adm["snapshot"]
    assert sha(snap) == adm["snapshot_sha256"], "snapshot hash"
    out = {s: [] for s in wanted}
    with gzip.open(snap, "rt") as f:
        for r in csv.DictReader(f):
            if r["session"] in out:
                out[r["session"]].append((int(r["ts_ns"]) // 1_000_000, float(r["open"]), float(r["high"]), float(r["low"]),
                                          float(r["close"]), float(r["volume"])))
    return out


def context_expected(cursor_ms: int) -> dict[str, tuple]:
    cut = datetime.fromtimestamp(cursor_ms / 1000, timezone.utc)
    exp = {}
    with gzip.open(ROOT / "data/historical/cftc_cot/COT-GC/derived/legacy_fo.csv.gz", "rt") as f:
        best = None
        for r in csv.DictReader(f):
            if r["available_conservative_et"] and datetime.fromisoformat(r["available_conservative_et"]) <= cut:
                if best is None or datetime.fromisoformat(r["available_conservative_et"]) >= datetime.fromisoformat(best["available_conservative_et"]):
                    best = r
        if best:
            exp["CFTC COT, COMEX gold (legacy)"] = (best["as_of"], int(float(best["noncomm_positions_long_all"])) - int(float(best["noncomm_positions_short_all"])))
    for path, field, label in (("UST-PAR-NOMINAL/derived/UST-PAR-NOMINAL.csv.gz", "BC_10YEAR", "US Treasury 10-year nominal par yield"),
                               ("UST-PAR-REAL/derived/UST-PAR-REAL.csv.gz", "TC_10YEAR", "US Treasury 10-year real par yield")):
        with gzip.open(ROOT / "data/historical/us_treasury" / path, "rt") as f:
            rows = [r for r in csv.DictReader(f) if r.get(field) and datetime.fromisoformat(r["available_conservative_et"]) <= cut]
        if rows:
            r = max(rows, key=lambda x: x["date"])
            exp[label] = (r["date"], float(r[field]))
    return exp


def main() -> int:
    from fastapi.testclient import TestClient
    from src.arca_intelligence import history
    from src.arca_intelligence.server import app
    client = TestClient(app)
    rng = random.Random(20261110)
    plan = {"XAUUSD-MASSIVE-FX": None, "GC-DATABENTO-HIST": "GOLD-GC-HIST-ADMISSION-v1-history",
            "MGC-DATABENTO-HIST": "GOLD-MGC-HIST-ADMISSION-v2-history"}
    results, failures = {}, []
    for dataset, admission in plan.items():
        table = client.get("/api/arca/v1/history/sessions", params={"dataset": dataset}).json()["sessions"]
        if admission is None:
            chosen = [t["session"] for t in table]
            source = xau_source()
        else:
            roll = [t["session"] for t in table if t["roll_event"]][:1]
            gap = [max(table, key=lambda t: t["longest_gap_minutes"])["session"]]
            early = [t["session"] for t in table if t["early_close"]][:1]
            chosen = sorted(set(rng.sample([t["session"] for t in table], 6) + roll + gap + early))
            source = snapshot_source(admission, set(chosen))
        for s in chosen:
            src = source[s]
            end = client.get("/api/arca/v1/history/frame", params={"dataset": dataset, "session": s,
                                                                   "cursor_ms": src[-1][0] + 60_000}).json()
            got = [(b["time"], b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in end["bars"]]
            want = [(wall(t), o, h, lo, c, v) for t, o, h, lo, c, v in src]
            mid_cursor = src[len(src) // 2][0] + 30_000                     # mid-minute: that bar is not yet closed
            mid = client.get("/api/arca/v1/history/frame", params={"dataset": dataset, "session": s, "cursor_ms": mid_cursor}).json()
            closed = [x for x in src if x[0] + 60_000 <= mid_cursor]
            causal = (len(mid["bars"]) == len(closed) and all(b["time"] <= wall(mid_cursor - 60_000) for b in mid["bars"]))
            exp = context_expected(mid_cursor)
            ctx = {c["source"]: (c["as_of"], c["values"].get("non_commercial_net", c["values"].get("yield_pct"))) for c in mid["context"]}
            no_fabrication = (not end["spread"]["available"]) and (admission is not None or all(b["volume"] == 0 for b in end["bars"]))
            row = {"bars": len(got), "source_rows": len(src), "bars_identical": got == want, "causal_at_mid": causal,
                   "context_matches": ctx == exp, "no_unavailable_fields": no_fabrication}
            results[f"{dataset}:{s}"] = row
            if not all(v for k, v in row.items() if isinstance(v, bool)):
                failures.append(f"{dataset}:{s}: {row}")
    blocked = client.get("/api/arca/v1/history/frame", params={"dataset": "GC-DATABENTO-HIST", "session": "2026-08-03"})
    quarantine_refused = True
    try:
        from src.data_acquisition import core
        core.assert_not_quarantined(ROOT / "data/historical/_quarantine/us_treasury")
        quarantine_refused = False
    except core.Refused:
        pass
    report = {"schema": "arca_history_view_verification_v1", "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "sessions_checked": len(results), "bars_compared": sum(r["bars"] for r in results.values()),
              "all_passed": not failures and blocked.status_code == 404 and quarantine_refused,
              "protected_session_refused": blocked.status_code == 404, "quarantine_path_refused": quarantine_refused,
              "failures": failures, "sessions": results,
              "method": "HTTP API output compared with the raw provider files or the re-hashed admitted snapshot, read independently"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: report[k] for k in ("sessions_checked", "bars_compared", "all_passed", "protected_session_refused",
                                             "quarantine_path_refused", "failures")}, indent=1))
    return 0 if report["all_passed"] else 7


if __name__ == "__main__":
    raise SystemExit(main())
