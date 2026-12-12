"""Admission of owned Databento NQ 1-minute bars 2010-06-07..2014-12-31 for NOISEBAND-NQ-v1 arm T3.

Owner approval 2026-11-25: "approve admission and registration".

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/noise_band_admit_nq2010.py

What it does:
- Checks structure only and builds one canonical regular-hours front-contract series. It computes no signal, no
  forward return and no statistic of any outcome.
- The protected-window guard runs before any file is read.
- Raw file hashes must equal the acquisition receipt.

Rules (fixed before running):
- Calendar: `configs/calendars/nyse_rth_2010-06-07_2018-12-31_nq_hist_v1.json`. Sessions are limited to 2010-06-07..2014-12-31.
  Early closes are never admitted (Arca convention).
- Outright quarterly contracts only (NQ[HMUZ]digit); spreads are dropped.
- Contract selection is causal: the outright with the most regular-hours volume in the previous scheduled session.
  For the first session, the most volume before 09:30 ET the same day.
- A session is admitted only if the selected contract:
  - has its 09:30 bar;
  - misses at most 5 of the 390 regular-hours minutes;
  - has every price on the 0.25 grid, with low <= open, close <= high;
  - has positive volume;
  - has no duplicate minutes.

Output:
- `data/futures/nq_hist_2010_2018_v1/admitted/NQ_rth_2010-06-07_2014-12-31.csv.gz`
- `reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json`
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.data_acquisition.protected import assert_permitted  # noqa: E402

RAW = ROOT / "data/futures/nq_hist_2010_2018_v1/raw"
RECEIPT = ROOT / "reports/research/nq_hist_2010_2018_v1/ACQUISITION_PARTIAL.json"
CALENDAR = ROOT / "configs/calendars/nyse_rth_2010-06-07_2018-12-31_nq_hist_v1.json"
OUT_DATA = ROOT / "data/futures/nq_hist_2010_2018_v1/admitted/NQ_rth_2010-06-07_2014-12-31.csv.gz"
OUT_REPORT = ROOT / "reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json"
START, END = "2010-06-07", "2014-12-31"
OUTRIGHT = re.compile(r"^NQ[HMUZ]\d$")
TICK = 0.25
MAX_MISSING = 5


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    assert_permitted("NQ", date.fromisoformat(START), date.fromisoformat(END))
    receipt = {f["file"]: f for f in json.loads(RECEIPT.read_text())["files"]}
    files = sorted(RAW.glob("ohlcv-1m_*.csv"))
    hashes = {}
    for f in files:
        h = sha(f)
        if receipt.get(f.name, {}).get("sha256") != h or not receipt[f.name].get("complete"):
            raise SystemExit(f"{f.name}: hash or completeness does not match the acquisition receipt")
        hashes[f.name] = h

    cal = json.loads(CALENDAR.read_text())
    early = set(cal["early_close"])  # dict: session -> CT close time
    scheduled = [d for d in cal["scheduled_sessions"] if START <= d <= END]

    parts = []
    for f in files:
        d = pd.read_csv(f, usecols=["ts_event", "open", "high", "low", "close", "volume", "symbol"], dtype={"symbol": str})
        d = d[d.symbol.str.match(OUTRIGHT)]
        et = pd.to_datetime(d.ts_event, utc=True).dt.tz_convert("America/New_York")
        d = d.assign(session=et.dt.strftime("%Y-%m-%d"), minute=(et.dt.hour * 60 + et.dt.minute).astype(int))
        parts.append(d.drop(columns="ts_event").assign(ts_event=d.ts_event.values))
    allrows = pd.concat(parts, ignore_index=True)
    allrows = allrows[(allrows.session >= "2010-06-04") & (allrows.session <= END)]
    rth = allrows[(allrows.minute >= 570) & (allrows.minute <= 959)]
    rth_vol = rth.groupby(["session", "symbol"]).volume.sum()

    admitted_frames, refused, rows, rolls = [], [], [], []
    prev_selected = None
    for i, day in enumerate(scheduled):
        if i == 0:
            pre = allrows[(allrows.session == day) & (allrows.minute < 570)].groupby("symbol").volume.sum()
            selected = pre.idxmax() if len(pre) else None
            basis = "pre-open volume, same day (first session)"
        else:
            prev = scheduled[i - 1]
            v = rth_vol.loc[prev] if prev in rth_vol.index.get_level_values(0) else pd.Series(dtype=float)
            selected = v.idxmax() if len(v) else prev_selected
            basis = f"previous session {prev} regular-hours volume"
        row = {"session": day, "selected_contract": selected, "basis": basis}
        issues = []
        if day in early:
            issues.append("early_close_not_admitted")
        g = rth[(rth.session == day) & (rth.symbol == selected)].sort_values("minute")
        if not len(g):
            issues.append("no_rows")
        else:
            if g.minute.duplicated().any():
                issues.append("duplicate_minutes")
            if g.minute.iloc[0] != 570:
                issues.append("no_0930_bar")
            missing = 390 - g.minute.nunique()
            row["missing_minutes"] = int(missing)
            if missing > MAX_MISSING:
                issues.append(f"missing_{missing}_minutes")
            p = g[["open", "high", "low", "close"]].to_numpy(float) / TICK
            if (np.abs(p - p.round()) > 1e-6).any():
                issues.append("off_tick_grid")
            if ((g.low > g[["open", "close"]].min(axis=1)) | (g.high < g[["open", "close"]].max(axis=1))).any():
                issues.append("ohlc_inconsistent")
            if (g.volume <= 0).any():
                issues.append("nonpositive_volume")
        if issues:
            refused.append({**row, "issues": issues})
        else:
            if prev_selected and selected != prev_selected:
                rolls.append({"session": day, "from": prev_selected, "to": selected})
            admitted_frames.append(g.assign(session_end_date=day, selected_contract=selected))
            rows.append(row)
        prev_selected = selected

    canon = pd.concat(admitted_frames, ignore_index=True)[
        ["session_end_date", "minute", "open", "high", "low", "close", "volume", "selected_contract", "ts_event"]]
    buf = io.StringIO()
    canon.to_csv(buf, index=False, float_format="%.6f")
    payload = buf.getvalue().encode()
    OUT_DATA.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_DATA, "wb") as raw_fh, gzip.GzipFile(fileobj=raw_fh, mode="wb", mtime=0) as fh:
        fh.write(payload)
    report = {
        "id": "NOISEBAND-NQ-2010-2014-ADMISSION-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "approval": "Owner 2026-11-25: 'approve admission and registration'",
        "outcome_blind": True, "signal_or_forward_return_computed": False,
        "window": [START, END], "calendar": str(CALENDAR.relative_to(ROOT)), "calendar_sha256": sha(CALENDAR),
        "raw_files_sha256": hashes, "definition_files_used": False,
        "scheduled_sessions": len(scheduled), "admitted_sessions": len(rows), "refused_sessions": len(refused),
        "refused": refused, "rolls": rolls,
        "sessions_with_missing_minutes": sum(1 for r in rows if r.get("missing_minutes")),
        "fresh_slice": {"range": ["2010-06-07", "2011-11-18"],
                        "admitted": sum(1 for r in rows if r["session"] <= "2011-11-18")},
        "canonical": {"path": str(OUT_DATA.relative_to(ROOT)), "rows": int(len(canon)),
                      "csv_sha256": hashlib.sha256(payload).hexdigest(), "gz_sha256": sha(OUT_DATA)},
    }
    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("scheduled_sessions", "admitted_sessions", "refused_sessions",
                                             "sessions_with_missing_minutes", "fresh_slice")}, indent=1))
    print("refused:", [(r["session"], r["issues"]) for r in refused])
    print("rolls:", len(rolls), "canonical rows:", len(canon))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
