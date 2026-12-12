"""SELECTIVE-ORB-v1: outcome-blind census of qualifying sessions on the consumed MNQ development bars.

Owner, 2026-12-08: "Run the MNQ census for SELECTIVE-ORB-v1." Gates v3 G3 allows an outcome-blind count on the actual
bars (counts only, recorded). This script counts sessions; it reads no price after the signal bar and computes no
trade, exit, return or R. It registers nothing and is not a trial.

Data: research_workbench.binding(), MNQ 2025-03-17..2026-01-02 (consumed development window; 199 admitted
regular-hours sessions of 390 minutes, 179 evaluation sessions). No overnight minutes exist in it.

FROZEN DEFINITION (written before any bar was read; one definition, no tuning):
- Opening range: the first 15 one-minute bars, 09:30-09:45 ET.
- Busy day: opening-range volume / mean opening-range volume of the previous 20 admitted sessions >= 1.5
  (the ORB15 v1.3 definition, src/backtest/tradingview_orb15_spec_v1_3.py:175-179).
- Breakout: the first completed 5-minute bar ending 09:50..11:00 ET whose close is >= range high + 1 tick (long) or
  <= range low - 1 tick (short). One per session; its direction is the trade direction.
- 1h trend: research_workbench.features, unchanged: the last completed 1h regular-hours bar at the signal bar's end has
  close > EMA20 > EMA50 and EMA50 above its value 3 bars earlier (mirror for short); 53-bar warm-up. Must equal the direction.
- 4h trend (a proxy: the data has no overnight minutes): 4h bars as a regular-hours chart draws them, 09:30-13:30 and the
  13:30-16:00 stub; the same EMA rule and 53-bar warm-up on the last bar completed at the signal bar's end. Must equal
  the direction.
- VWAP: the signal bar's close is on the trade side of the session VWAP (one-minute typical price, 09:30 to the signal
  bar's end).
- Qualifying session: an evaluation session that passes all of the above.

KILL LINE (the red team's, fixed first): qualifying sessions must reach 31 per 179 evaluation sessions (about 44 a
year). The 4h warm-up leaves some evaluation sessions unable to qualify, so the line is applied as a rate:
PASS when qualifying >= ceil(31/179 x sessions where every filter is defined). Below it: STARVED.

Report-only, never the verdict: the same count at RVOL thresholds 1.0, 1.25 and 2.0, and each filter stage alone.

Run:  OMP_NUM_THREADS=1 .venv/bin/python scripts/research/selective_orb_census.py
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.data_acquisition import protected  # noqa: E402

OUT = ROOT / "reports/research/selective_orb_2026-12-08/CENSUS_MNQ_v1.json"
TICK, RVOL_MIN, BASELINE, WARM = 0.25, 1.5, 20, 52
KILL_NUM, KILL_DEN = 31, 179
NEIGHBOURS = (1.0, 1.25, 2.0)


def trend(bars: pd.DataFrame) -> pd.DataFrame:
    b = bars.sort_values("bar_end_utc").reset_index(drop=True)
    e20, e50 = b.close.ewm(span=20, adjust=False).mean(), b.close.ewm(span=50, adjust=False).mean()
    t = np.where((b.close > e20) & (e20 > e50) & (e50 > e50.shift(3)), 1, np.where((b.close < e20) & (e20 < e50) & (e50 < e50.shift(3)), -1, 0))
    b["trend4"] = t.astype(float)
    b.loc[b.index < WARM, "trend4"] = np.nan  # undefined in the warm-up, so those sessions cannot qualify
    return b[["bar_end_utc", "trend4"]]


def four_hour(minute: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, g in minute.groupby("session_end_date", sort=True):
        m = (g.bar_start_et.dt.hour * 60 + g.bar_start_et.dt.minute) - 570
        for _, s in g.groupby((m // 240).astype(int), sort=True):
            rows.append({"bar_end_utc": s.bar_start_utc.iloc[-1] + pd.Timedelta(minutes=1), "close": float(s.close.iloc[-1])})
    return trend(pd.DataFrame(rows))


def main() -> int:
    info = w.binding()
    ev = [str(s) for s in info["evaluation_sessions"]]
    protected.assert_permitted("MNQ", date.fromisoformat(min(map(str, info["admitted_sessions"]))), date.fromisoformat(max(map(str, info["admitted_sessions"]))))
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if w.sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("snapshot hash mismatch")
    minute = minute.assign(session_end_date=minute.session_end_date.astype(str)).sort_values("bar_start_utc")
    if set(minute.session_end_date) != set(map(str, info["admitted_sessions"])):
        raise SystemExit("snapshot session allowlist mismatch")
    five = w.features(minute, 5)  # completed 5m bars with the frozen 1h trend joined as-of the bar end
    five = pd.merge_asof(five.sort_values("bar_end_utc"), four_hour(minute), on="bar_end_utc", direction="backward")
    five["session_end_date"] = five.session_end_date.astype(str)
    rows, or_volume = [], []
    for day, m in minute.groupby("session_end_date", sort=True):
        opening = m.iloc[:15]
        vol = float(opening.volume.sum())
        base = float(np.mean(or_volume[-BASELINE:])) if len(or_volume) >= BASELINE else float("nan")
        or_volume.append(vol)
        if day not in ev:
            continue
        hi, lo = float(opening.high.max()), float(opening.low.min())
        bars = five[five.session_end_date.eq(day)]
        clock = bars.bar_end_et.dt.hour * 60 + bars.bar_end_et.dt.minute
        row = {"session": day, "rvol": vol / base if base > 0 else float("nan"), "direction": 0, "t1": float("nan"), "t4": float("nan"), "vwap_side": False}
        for _, r in bars[(clock >= 590) & (clock <= 660)].iterrows():
            d = 1 if r.close >= hi + TICK else -1 if r.close <= lo - TICK else 0
            if d:
                upto = m[m.bar_start_utc < r.bar_end_utc]
                vwap = float((((upto.high + upto.low + upto.close) / 3) * upto.volume).sum() / upto.volume.sum())
                row.update(direction=d, t1=float(r.trend), t4=float(r.trend4), vwap_side=bool(d * (float(r.close) - vwap) > 0),
                           signal_et=r.bar_end_et.strftime("%H:%M"))
                break
        rows.append(row)
    t = pd.DataFrame(rows)
    defined = t.rvol.notna() & ~(t.direction.ne(0) & (t.t1.isna() | t.t4.isna()))
    # A session with no breakout is defined (it simply does not qualify); a breakout in the 4h warm-up is not.
    brk = t.direction.ne(0)
    a1, a4 = brk & t.t1.eq(t.direction), brk & t.t4.eq(t.direction)

    def full(th):
        return defined & t.rvol.ge(th) & a1 & a4 & t.vwap_side

    q = full(RVOL_MIN)
    n_def = int(defined.sum())
    line = math.ceil(KILL_NUM / KILL_DEN * n_def)
    month = t[q].session.str[:7].value_counts().sort_index()
    result = {
        "study": "SELECTIVE-ORB-v1 census (outcome-blind, counts only; not a trial, nothing registered)",
        "owner_approval": "2026-12-08: \"Run the MNQ census for SELECTIVE-ORB-v1.\"",
        "data": "research_workbench.binding() MNQ development 2025-03-17..2026-01-02 (consumed, reused, disclosed); regular hours only",
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "snapshot_sha256": info["sha256"],
        "sessions": {"evaluation": len(t), "all_filters_defined": n_def, "undefined_4h_warmup_breakouts": int((~defined).sum())},
        "stages_frozen_definition": {
            "rvol_ge_1_5": int(t.rvol.ge(RVOL_MIN).sum()),
            "rvol_and_breakout_by_1100": int((t.rvol.ge(RVOL_MIN) & brk).sum()),
            "rvol_breakout_1h_aligned": int((t.rvol.ge(RVOL_MIN) & a1).sum()),
            "rvol_breakout_1h_4h_aligned": int((defined & t.rvol.ge(RVOL_MIN) & a1 & a4).sum()),
            "qualifying_all_filters": int(q.sum()),
        },
        "qualifying": {"long": int((q & t.direction.eq(1)).sum()), "short": int((q & t.direction.eq(-1)).sum()),
                       "by_month": {k: int(v) for k, v in month.items()}, "sessions": t[q].session.tolist(),
                       "per_252_sessions": round(float(q.sum()) / n_def * 252, 1) if n_def else None},
        "kill_line": {"rule": f"qualifying >= ceil({KILL_NUM}/{KILL_DEN} x defined sessions)", "needed": line,
                      "verdict": "PASS" if int(q.sum()) >= line else "STARVED"},
        "each_filter_alone_report_only": {
            "breakout_by_1100": int(brk.sum()), "breakout_1h_aligned": int(a1.sum()), "breakout_4h_aligned": int((defined & a4).sum()),
            "breakout_1h_4h_aligned": int((defined & a1 & a4).sum()), "breakout_on_vwap_side": int((brk & t.vwap_side).sum()),
            "rvol_quantiles": {str(p): round(float(t.rvol.quantile(p)), 3) for p in (0.5, 0.75, 0.9, 0.95, 0.99)},
        },
        "rvol_neighbours_report_only": {str(th): {"rvol_days": int(t.rvol.ge(th).sum()), "qualifying_all_filters": int(full(th).sum())} for th in NEIGHBOURS},
        "limitations": ["one 9.5-month window, 179 sessions, one market", "the 4h trend is a regular-hours proxy; no overnight bars exist in this data",
                        "volume is the selected contract's; roll weeks can distort the 20-session baseline", "counts only: says nothing about profitability"],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
