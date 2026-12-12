"""FLOWTREND rule F: outcome-blind count of clean signals on the consumed MNQ development bars.

Owner, 2026-12-08: asked for "frequency-verified" green-team builds of the above-average volume and momentum thesis.
Gates v3 G3 allows an outcome-blind count on the actual bars (counts only, recorded). This script counts signals.
It reads no price after a signal bar and computes no fill, exit, return or R outcome. It registers nothing and is
not a trial.

Data: research_workbench.binding(), MNQ 2025-03-17..2026-01-02 (consumed development window, regular hours only).

FROZEN DEFINITION (the green team's rule F, reports/research/green_team_2026-12-08/GREEN_BUILDS.md; written before
any bar was read for it):
- 5-minute bars, stamped at bar end. W = the six bars ending at t, all in the same session. V30 = W's volume.
  M30 = close(t) - open of W's first bar.
- Ranks: the same clock slot over the previous 40 admitted sessions, all 40 required. rankV = share of those V30
  strictly below today's; rankM likewise on |M30|.
- Signal: 0.60 <= rankV < 0.95, 0.60 <= rankM < 0.95 and sign(M30) = D.
- D: the common sign of the 1h and 4h trend states at the bar end, else no trade. Regular-hours proxies, as in
  scripts/research/selective_orb_census.py: the workbench's 1h trend, and 4h bars 09:30-13:30 and 13:30-16:00 with
  the same EMA rule and 53-bar warm-up.
- Decisions: bar ends 10:00..15:00 ET.
- Clean spacing: the next decision is at least 120 minutes after the previous signal; at most 2 signals a session.
  (The rule's longest hold is 90 minutes, so signals cannot overlap; no exit is read.)
- Evaluated sessions: the binding's evaluation sessions with 40 prior admitted sessions, skipping any session whose
  selected contract differs from the previous admitted session's.
- Risk unit, reported only: R = 0.30 x the mean true range of the prior 14 admitted sessions (regular hours).

LINES (the green team's, fixed first), on clean signals per evaluated session under the both-aligned D:
>= 0.50 PROCEED; < 0.32 (80 a year) STARVED, and D becomes the 4h state alone if that reaches 0.50; between: MARGINAL.

Report-only: the same clean count with D = 1h alone, 4h alone and no trend filter, and the ladder of decision bars.

Run:  OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_census.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from selective_orb_census import four_hour  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.data_acquisition import protected  # noqa: E402

OUT = ROOT / "reports/research/green_team_2026-12-08/FLOWTREND_CENSUS_MNQ_v1.json"
LOOKBACK, LO, HI, SPACING, MAX_PER_SESSION, FIRST, LAST = 40, 0.60, 0.95, 120, 2, 600, 900
PROCEED, STARVED = 0.50, 0.32


def clean(day_rows: pd.DataFrame, mode: str) -> list[dict]:
    out, last = [], None
    for r in day_rows.itertuples():
        if len(out) >= MAX_PER_SESSION or (last is not None and r.slot - last < SPACING) or not r.band:
            continue
        d = {"both": r.t1 if r.t1 == r.t4 else 0, "h1": r.t1, "h4": r.t4, "none": r.side}[mode]
        if d != 0 and d == r.side:
            out.append({"session": r.session, "slot": int(r.slot), "side": int(r.side)})
            last = r.slot
    return out


def main() -> int:
    info = w.binding()
    admitted = sorted(map(str, info["admitted_sessions"]))
    protected.assert_permitted("MNQ", date.fromisoformat(admitted[0]), date.fromisoformat(admitted[-1]))
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if w.sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("snapshot hash mismatch")
    minute = minute.assign(session_end_date=minute.session_end_date.astype(str)).sort_values("bar_start_utc")
    if set(minute.session_end_date) != set(admitted):
        raise SystemExit("snapshot session allowlist mismatch")
    five = w.features(minute, 5)
    five = pd.merge_asof(five.sort_values("bar_end_utc"), four_hour(minute), on="bar_end_utc", direction="backward")
    five["session"] = five.session_end_date.astype(str)
    five["slot"] = five.bar_end_et.dt.hour * 60 + five.bar_end_et.dt.minute
    g = five.groupby("session", sort=False)
    five["v30"] = g.volume.transform(lambda s: s.rolling(6).sum())
    five["m30"] = five.close - g.open.shift(5)
    five = five[(five.slot >= FIRST) & (five.slot <= LAST)].dropna(subset=["v30", "m30"])
    v = five.pivot(index="session", columns="slot", values="v30").reindex(admitted)
    a = five.assign(am=five.m30.abs()).pivot(index="session", columns="slot", values="am").reindex(admitted)

    def rank(table: pd.DataFrame) -> pd.DataFrame:
        x = table.to_numpy(dtype=float)
        out = np.full_like(x, np.nan)
        for i in range(LOOKBACK, len(x)):
            past = x[i - LOOKBACK:i]
            ok = ~np.isnan(past).any(axis=0) & ~np.isnan(x[i])
            out[i, ok] = (past[:, ok] < x[i, ok]).mean(axis=0)
        return pd.DataFrame(out, index=table.index, columns=table.columns)

    rv = rank(v).stack().rename("rank_v")
    rm = rank(a).stack().rename("rank_m")
    t = five.set_index(["session", "slot"]).join(rv).join(rm).reset_index().dropna(subset=["rank_v", "rank_m"])
    contract = minute.groupby("session_end_date", sort=True).selected_contract.first()
    rolled = set(contract.index[contract.ne(contract.shift())][1:])
    sessions = [s for s in map(str, info["evaluation_sessions"]) if admitted.index(s) >= LOOKBACK and s not in rolled]
    t = t[t.session.isin(sessions)].sort_values(["session", "slot"])
    t["side"] = np.sign(t.m30).astype(int)
    t["t1"] = t.trend.fillna(0).astype(int)
    t["t4"] = t.trend4.fillna(0).astype(int)
    vol_band = t.rank_v.ge(LO) & t.rank_v.lt(HI)
    t["band"] = vol_band & t.rank_m.ge(LO) & t.rank_m.lt(HI) & t.side.ne(0)
    n = len(sessions)
    signals = {mode: [x for _, day in t.groupby("session", sort=True) for x in clean(day, mode)] for mode in ("both", "h1", "h4", "none")}
    both = pd.DataFrame(signals["both"], columns=["session", "slot", "side"])
    per = {mode: round(len(rows) / n, 3) for mode, rows in signals.items()}
    daily = minute.groupby("session_end_date", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    tr = pd.concat([daily.high - daily.low, (daily.high - daily.close.shift()).abs(), (daily.low - daily.close.shift()).abs()], axis=1).max(axis=1)
    r_points = (0.30 * tr.shift().rolling(14).mean()).reindex(sessions)
    rate = per["both"]
    verdict = "PROCEED" if rate >= PROCEED else "STARVED" if rate < STARVED else "MARGINAL"
    result = {
        "study": "FLOWTREND rule F census (outcome-blind, counts only; not a trial, nothing registered)",
        "owner_request": "2026-12-08: frequency-verified green-team builds of the above-average volume and momentum thesis",
        "data": "research_workbench.binding() MNQ development 2025-03-17..2026-01-02 (consumed, reused, disclosed); regular hours only",
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "snapshot_sha256": info["sha256"],
        "sessions": {"evaluated": n, "first": sessions[0], "last": sessions[-1], "roll_sessions_skipped": sorted(rolled & set(map(str, info["evaluation_sessions"])))},
        "clean_signals_both_aligned": {"count": len(both), "per_session": rate, "per_252_sessions": round(rate * 252, 1),
                                       "long": int(both.side.eq(1).sum()), "short": int(both.side.eq(-1).sum()),
                                       "sessions_with_a_signal": int(both.session.nunique()),
                                       "by_month": {k: int(x) for k, x in both.session.str[:7].value_counts().sort_index().items()},
                                       "by_30_minute_bin_start": {f"{b // 60:02d}:{b % 60:02d}": int(x) for b, x in ((both.slot - 5) // 30 * 30).value_counts().sort_index().items()}},
        "lines": {"proceed_at": PROCEED, "starved_below": STARVED, "verdict": verdict,
                  "four_hour_alone_fallback_per_session": per["h4"], "fallback_reaches_0_50": bool(per["h4"] >= PROCEED)},
        "clean_signals_per_session_report_only": {"one_hour_alone": per["h1"], "four_hour_alone": per["h4"], "no_trend_filter": per["none"]},
        "decision_bar_ladder_report_only": {
            "decision_bars": int(len(t)), "volume_band": int(vol_band.sum()), "volume_and_momentum_band": int(t.band.sum()),
            "band_and_1h_aligned": int((t.band & t.t1.eq(t.side)).sum()), "band_and_4h_aligned": int((t.band & t.t4.eq(t.side)).sum()),
            "band_and_both_aligned": int((t.band & t.t1.eq(t.side) & t.t4.eq(t.side)).sum())},
        "risk_unit_report_only": {"median_r_points": round(float(r_points.median()), 1), "p10": round(float(r_points.quantile(0.1)), 1),
                                  "p90": round(float(r_points.quantile(0.9)), 1), "share_sessions_r_le_200_points": round(float(r_points.le(200).mean()), 3),
                                  "cost_r_at_median_2_82_usd_per_mnq": round(2.82 / (2 * float(r_points.median())), 4)},
        "limitations": ["one 9.5-month window, one market, already used by many rules", "1h and 4h trends are regular-hours proxies, not the Globex bars the builds specify",
                        "counts only: says nothing about profitability or fills"],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
