"""Admission v3: the front contract's full Globex session, warm-up and development only.

Rebuilt from the raw pages of GOLD-MGC-ACQUISITION-WARMUP-DEV-v1 (hash-checked). The front contract
per session is the one chosen by admission v2 (roll rule v2). Minutes kept: same contract, same
session_end_date, from 18:00 ET of the prior calendar day to before 17:00 ET. Never filled.
Structure only: no signal or outcome is computed.

    .venv/bin/python scripts/gold/admit_mgc_full_session.py
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.gold import registry_events as events, sessions, specs  # noqa: E402

DATA = ROOT / "data/futures/gold_mgc_v1"
OUT = ROOT / "reports/futures/claude_research/gold_mgc_v1"
ACQ = "GOLD-MGC-ACQUISITION-WARMUP-DEV-v1"
V2 = "GOLD-MGC-ADMISSION-WARMUP-DEV-v2"
NAME = "GOLD-MGC-ADMISSION-FULL-SESSION-v3"
PERMITTED = ("warmup", "development")


def read_gz(path):
    with gzip.open(path, "rt", encoding="utf-8") as h:
        return json.load(h)


def main() -> int:
    events.require("dataset_admission", V2)
    receipt = events.require("dataset_acquisition_receipt", ACQ + "-RECEIPT")["payload"]
    table = pd.read_csv(OUT / "admission_sessions_v2.csv")
    frames = {}
    for r in receipt["receipts"]:
        folder = DATA / "raw" / r["ticker"]
        for name, digest in r["raw_sha256"].items():
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError(f"{r['ticker']}/{name} hash differs from its receipt")
        rows = [x for p in sorted(folder.glob("page_*.json.gz")) for x in (read_gz(p).get("results") or [])]
        frames[r["ticker"]] = pd.DataFrame(rows)
    parts, summary = [], []
    for row in table.itertuples():
        if not isinstance(row.contract, str) or specs.partition_of(row.session) not in PERMITTED:
            continue
        f = frames[row.contract]
        f = f[f.session_end_date.astype(str) == row.session]
        day = pd.Timestamp(row.session)
        lo = pd.Timestamp(f"{(day - pd.Timedelta(days=1)).date()} 18:00", tz=sessions.ET).tz_convert("UTC").value
        hi = pd.Timestamp(f"{day.date()} 17:00", tz=sessions.ET).tz_convert("UTC").value
        f = f[(f.window_start >= lo) & (f.window_start < hi)].sort_values("window_start")
        expected = int((hi - lo) // 60_000_000_000)
        gaps = f.window_start.diff().dropna() // 60_000_000_000
        summary.append({"session": row.session, "partition": row.partition, "contract": row.contract, "minutes": len(f), "possible_minutes": expected,
                        "longest_gap_minutes": int(gaps.max() - 1) if len(gaps) else None, "roll_event": bool(row.roll_event),
                        "calendar_reason": row.calendar_reason, "early_close": row.early_close})
        parts.append(pd.DataFrame({"ts_ns": f.window_start.astype("int64").values, "session": row.session, "contract": row.contract,
                                   "open": f.open.values, "high": f.high.values, "low": f.low.values, "close": f.close.values,
                                   "volume": f.volume.values}))
    series = pd.concat(parts, ignore_index=True)
    if not series.ts_ns.is_monotonic_increasing or series.ts_ns.duplicated().any():
        raise RuntimeError("full-session series is not strictly ordered")
    snap = DATA / "normalized/MGC_front_full_session_warmup_dev_v3.csv.gz"
    series.to_csv(snap, index=False, compression="gzip", float_format="%.10g")
    snap_sha = hashlib.sha256(snap.read_bytes()).hexdigest()
    s = pd.DataFrame(summary)
    s.to_csv(OUT / "admission_sessions_v3.csv", index=False)
    report = {"name": NAME, "instrument": "MGC", "acquisition": ACQ, "front_from": V2, "snapshot": str(snap.relative_to(ROOT)),
              "snapshot_sha256": snap_sha, "rows": int(len(series)), "sessions": {p: int((s.partition == p).sum()) for p in PERMITTED},
              "median_minutes_present": float(s.minutes.median()), "sessions_with_gap_over_5": int((s.longest_gap_minutes > 5).sum()),
              "plan_sha256": specs.plan_sha256(), "limits": ["Structure only", "Validation and holdout not on disk",
                                                             "Per-hypothesis gap rule applied by the engine, not here"]}
    (OUT / "admission_v3.json").write_text(json.dumps(report, indent=2) + "\n")
    events.record("dataset_admission", NAME, {k: report[k] for k in ("instrument", "acquisition", "front_from", "snapshot", "snapshot_sha256",
                                                                     "rows", "sessions", "plan_sha256")}, source="scripts/gold/admit_mgc_full_session.py")
    print(json.dumps({k: report[k] for k in ("rows", "sessions", "median_minutes_present", "sessions_with_gap_over_5", "snapshot_sha256")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
