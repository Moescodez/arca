"""Synthetic self-tests for MNQ-SWEEP-IFVG-v1 (docs/research/sweep_ifvg/SPEC_v1.json). No market data is read."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.backtest import replay_engine as base
from src.research import sweep_ifvg as sx

TZ = "America/New_York"
NOOP = lambda *a, **k: None


def minutes_from_5m(day: str, bars5: list[tuple], start="09:30", contract="NQM0", volume=5000.0) -> pd.DataFrame:
    """Each 5-minute (o, h, l, c) becomes 5 minutes: open, high leg, low leg, move to close, flat close."""
    t0 = pd.Timestamp(f"{day} {start}", tz=TZ)
    rows = []
    for k, (o, h, l, c) in enumerate(bars5):
        path = [(o, o, o, o), (o, h, min(o, c), o), (o, o, l, o), (o, max(o, c), min(o, c), c), (c, c, c, c)]
        for n, (po, ph, pl, pc) in enumerate(path):
            ts = t0 + pd.Timedelta(minutes=5 * k + n)
            rows.append({"bar_start_et": ts, "open": po, "high": max(ph, po, pc), "low": min(pl, po, pc), "close": pc,
                         "volume": volume / 5})
    f = pd.DataFrame(rows)
    f["bar_start_utc"] = f.bar_start_et.dt.tz_convert("UTC")
    f["session_end_date"] = day
    f["selected_contract"] = contract
    f["instrument"] = "MNQ"
    return f


def full_session(day: str, bars5: list[tuple], filler=None) -> pd.DataFrame:
    """Pad to 78 five-minute bars (390 minutes) with flat bars at the last close (or `filler`)."""
    last = bars5[-1][3] if bars5 else 100.0
    pad = [(filler or last,) * 4] * (78 - len(bars5))
    return minutes_from_5m(day, list(bars5) + pad)


def run_rules(frame: pd.DataFrame, levels: dict, arm: str, target="LIQUIDITY", reward=None):
    data = base.MinuteData(frame.reset_index(drop=True))
    rules = sx.SweepIfvgRules.bind(levels)(sx.config(arm, target, reward), sorted(set(frame.session_end_date)), sx.TICK)
    signals = []
    for i in range(data.n):
        s = rules.on_minute(data.bar(i), NOOP)
        if s:
            signals.append(s)
    return signals, rules.log


LV = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {"PDH": 104.0, "ASIA_HIGH": 108.0}}}

# ------------------------------------------------------------------------------------------------ levels


def test_session_levels_windows_coverage_and_causal_cut():
    day = "2024-01-03"
    idx = pd.date_range(f"2024-01-02 09:30", f"{day} 09:40", freq="min", tz=TZ)
    p = pd.Series(110.0, index=idx)
    p[(idx >= pd.Timestamp("2024-01-02 09:30", tz=TZ)) & (idx < pd.Timestamp("2024-01-02 16:00", tz=TZ))] = 105.0
    p[pd.Timestamp("2024-01-02 12:00", tz=TZ)] = 100.0                            # prior RTH low
    p[pd.Timestamp("2024-01-02 13:00", tz=TZ)] = 115.0                            # prior RTH high
    p[pd.Timestamp("2024-01-02 21:00", tz=TZ)] = 107.0                            # Asia low
    p[pd.Timestamp("2024-01-03 03:00", tz=TZ)] = 108.0                            # London low
    p[pd.Timestamp("2024-01-03 09:35", tz=TZ)] = 50.0                             # after the open: must be invisible
    bars = pd.DataFrame({"ts": idx, "open": p.values, "high": p.values, "low": p.values, "close": p.values})
    out = sx.session_levels(bars, day, "2024-01-02")
    assert out["sell"] == {"PDL": 100.0, "ASIA_LOW": 107.0, "LONDON_LOW": 108.0}
    assert out["buy"]["PDH"] == 115.0
    # London traded below the Asia low? no (108 > 107): Asia low stays; now make pre-open trade through the Asia low
    bars.loc[bars.ts == pd.Timestamp(f"{day} 07:00", tz=TZ), "low"] = 106.75
    out2 = sx.session_levels(bars, day, "2024-01-02")
    assert "ASIA_LOW" not in out2["sell"] and "PDL" in out2["sell"]
    # thin coverage removes a window
    thin = bars[~((bars.ts >= pd.Timestamp(f"{day} 02:00", tz=TZ)) & (bars.ts < pd.Timestamp(f"{day} 04:00", tz=TZ)))]
    assert "LONDON_LOW" not in sx.session_levels(thin, day, "2024-01-02")["sell"]


# ------------------------------------------------------------------------------------------------ arm A / arm B rules


def test_arm_a_sweep_reclaim_signal_geometry_and_target():
    day = "2024-01-02"
    bars = [(101, 101.5, 100.5, 101), (101, 101, 99.5, 100.5)]               # sweep 99.5 <= 99.75, close 100.5 >= 100.25
    sig, log = run_rules(full_session(day, bars), LV, "A")
    assert len(sig) == 1
    s = sig[0]
    assert s["signal_time"].startswith(f"{day}T09:40") and s["stop"] == 99.25 and s["limit"] == 100.75
    # risk 1.5; PDH 104 -> target 103.75, R = 3.0/1.5 = 2.0 (allowed, <= 2)
    assert s["target_price"] == 103.75 and s["planned_r"] == pytest.approx(2.0)


def test_arm_a_skips_when_no_target_in_1r_2r_and_level_is_consumed():
    lv = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {"PDH": 106.0}}}
    bars = [(101, 101.5, 100.5, 101), (101, 101, 99.5, 100.5), (100.5, 100.5, 99.0, 100.75)]
    sig, log = run_rules(full_session("2024-01-02", bars), lv, "A")
    assert sig == [] and [r["status"] for r in log] == ["NO_TARGET_IN_1R_2R"]     # R = (105.75-100.75)/1.5 > 2


def test_no_reclaim_within_six_bars_kills_the_sequence():
    bars = [(101, 101.5, 100.5, 101)] + [(99.5, 99.75, 99.0, 99.5)] * 6 + [(99.5, 101, 99.5, 100.75)]
    sig, log = run_rules(full_session("2024-01-02", bars), LV, "A")
    assert sig == [] and log == []


def ifvg_bars():
    return [(106, 106.5, 105.0, 105.25),       # b0 low 105.0  -> FVG top
            (105.25, 105.25, 103.0, 103.25),   # b1 displacement
            (103.25, 104.0, 101.5, 101.75),    # b2 high 104.0 <= 105.0 - tick -> bearish FVG [104, 105]
            (101.75, 102, 99.5, 100.5),        # b3 sweep PDL 100 and reclaim (close 100.5)
            (100.5, 103, 100.25, 102.75),      # b4 above L, still below FVG top
            (102.75, 105.5, 102.5, 105.25)]    # b5 close 105.25 >= 105.25 -> inversion


def test_arm_b_ifvg_signal_after_reclaim():
    lv = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {"PDH": 113.0}}}
    sig, log = run_rules(full_session("2024-01-02", ifvg_bars()), lv, "B")
    assert len(sig) == 1
    s = sig[0]
    assert s["fvg_top"] == 105.0 and s["stop"] == 99.25 and s["limit"] == 105.5
    assert s["signal_time"].startswith("2024-01-02T10:00")
    # risk 6.25; PDH 113 -> target 112.75, R = 7.25/6.25 = 1.16
    assert s["target_price"] == 112.75 and 1 <= s["planned_r"] <= 2


def test_arm_b_cancelled_by_new_low_after_reclaim():
    lv = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {"PDH": 113.0}}}
    bars = ifvg_bars()
    bars[4] = (100.5, 101, 99.25, 100.5)        # new low below the sweep low 99.5 after the reclaim
    sig, _ = run_rules(full_session("2024-01-02", bars), lv, "B")
    assert sig == []


def test_arm_b_needs_an_fvg_not_inverted_before_the_sweep():
    lv = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {"PDH": 113.0}}}
    bars = ifvg_bars()
    bars.insert(3, (101.75, 105.5, 101.5, 105.25))   # inverts the FVG before the sweep
    bars.insert(4, (105.25, 105.25, 101.5, 101.75))
    sig, _ = run_rules(full_session("2024-01-02", bars), lv, "B")
    assert sig == []


def test_fixed_r_exploratory_target():
    sig, _ = run_rules(full_session("2024-01-02", [(101, 101.5, 100.5, 101), (101, 101, 99.5, 100.5)]), LV, "A", "FIXED_R", 1.5)
    assert sig[0]["target_price"] == 103.0          # 100.75 + 1.5 * 1.5 = 103.0


def test_equal_highs_become_a_target():
    lv = {"2024-01-02": {"sell": {"PDL": 100.0}, "buy": {}}}
    bars = [(102, 102.5, 101.5, 102), (102, 102.5, 101.5, 102), (102, 103.0, 101.75, 102),   # pivot high 103.0 at bar 2
            (102, 102.25, 101.5, 101.75), (101.75, 102, 101.5, 101.75),
            (101.75, 103.25, 101.5, 102), (102, 102.25, 101.5, 101.75), (101.75, 102.0, 101.5, 101.75),  # pivot 103.25 at bar 5
            (101.75, 101.75, 99.5, 100.5)]                                    # sweep + reclaim at bar 8
    # bar 5 (103.25) trades above 103.0 + tick -> the 103.0/103.25 pair is taken by its own second pivot? level = 103.25
    sig, log = run_rules(full_session("2024-01-02", bars), lv, "A")
    assert len(sig) == 1 and sig[0]["target_name"].startswith("EQUAL_HIGHS")
    assert sig[0]["target_price"] == 103.0          # 103.25 - tick


# ------------------------------------------------------------------------------------------------ causality


def random_sessions(days, seed=5):
    rng = np.random.default_rng(seed)
    frames, price = [], 100.0
    for day in days:
        bars = []
        for _ in range(78):
            o = price
            c = round((o + rng.normal(0, 0.6)) * 4) / 4
            h = max(o, c) + round(abs(rng.normal(0, .4)) * 4) / 4
            l = min(o, c) - round(abs(rng.normal(0, .4)) * 4) / 4
            bars.append((o, h, l, c))
            price = c
        frames.append(minutes_from_5m(day, bars))
    return pd.concat(frames, ignore_index=True)


def test_prefix_invariance_and_future_perturbation():
    days = ["2024-01-02", "2024-01-03", "2024-01-04"]
    frame = random_sessions(days)
    lv = {d: {"sell": {"PDL": float(frame[frame.session_end_date == d].open.iloc[0] - 1.0)},
              "buy": {"PDH": float(frame[frame.session_end_date == d].open.iloc[0] + 3.0)}} for d in days}
    for arm in ("A", "B"):
        _, full_log = run_rules(frame, lv, arm)
        for cut in (400, 600, 900, 1100):
            _, cut_log = run_rules(frame.iloc[:cut], lv, arm)
            stamp = frame.bar_start_et.iloc[cut]
            before = [r for r in full_log if pd.Timestamp(r["iso_end"]) <= stamp]
            assert [(r["iso_end"], r["status"], r.get("stop")) for r in cut_log] == \
                   [(r["iso_end"], r["status"], r.get("stop")) for r in before]
            bent = frame.copy()
            later = bent.index >= cut
            bent.loc[later, ["open", "high", "low", "close"]] += 7.0
            _, bent_log = run_rules(bent, lv, arm)
            assert [r["iso_end"] for r in bent_log if pd.Timestamp(r["iso_end"]) <= stamp] == [r["iso_end"] for r in before]


# ------------------------------------------------------------------------------------------------ engine account rules


def engine_frame(day, path):
    """390 one-minute bars: flat at 100 except the given {minute_index: (o,h,l,c)}."""
    t0 = pd.Timestamp(f"{day} 09:30", tz=TZ)
    rows = []
    for k in range(390):
        o, h, l, c = path.get(k, (100.0, 100.0, 100.0, 100.0))
        rows.append({"bar_start_et": t0 + pd.Timedelta(minutes=k), "open": o, "high": h, "low": l, "close": c, "volume": 2000.0})
    f = pd.DataFrame(rows)
    f["bar_start_utc"] = f.bar_start_et.dt.tz_convert("UTC")
    f["session_end_date"] = day
    f["selected_contract"] = "NQM0"
    f["instrument"] = "MNQ"
    return f


def test_sizing_lockout_and_attempt_cap():
    day = "2024-01-02"
    # twin signals at 09:40 (index 9 close) and 10:00 (29) and 10:20 (49); stop distance 3 points, 2R
    path = {10: (100.0, 100.0, 96.5, 96.5)}           # first trade stopped (stop = 100.25-3 = 97.25)
    f = engine_frame(day, path)
    data = base.MinuteData(f)
    info = {"evaluation_sessions": [day], "roll_sessions": []}
    sched = {(day, 580): (3.0, 2.0), (day, 600): (3.0, 2.0), (day, 620): (3.0, 2.0)}
    e = sx.run_twins(data, info, sched, slip=1)
    per = (3.0 + 3 * .25) * 2 + 1.22
    assert e.trades[0]["quantity"] == int(200 // per) == 22
    loss = -e.trades[0]["net_pnl"]
    assert loss == pytest.approx((100.25 - 97.0) * 2 * 22 + 1.22 * 22)       # stop 97.25 less 1 tick slippage
    second = e.decisions[1]
    # the second attempt may only use what is left of the $200 daily budget
    assert second["risk_cap"] == pytest.approx(200 - loss) and second["planned_quantity"] == int((200 - loss) // per) == 3
    assert -sum(t["net_pnl"] for t in e.trades) <= 200 + 1e-9
    assert sx.audit_trades(e) == []


def test_two_trade_cap_after_winners():
    day = "2024-01-02"
    path = {12: (100.25, 106.75, 100.25, 106.5)}       # first trade target (100.25 + 2*3 = 106.25) hit
    for k in range(13, 390):
        path[k] = (106.5, 106.5, 106.5, 106.5)
    path[31] = (106.5, 113.25, 106.5, 113.0)
    for k in range(32, 390):
        path[k] = (113.0, 113.0, 113.0, 113.0)
    f = engine_frame(day, path)
    info = {"evaluation_sessions": [day], "roll_sessions": []}
    sched = {(day, 580): (3.0, 2.0), (day, 600): (3.0, 2.0), (day, 640): (3.0, 2.0)}
    e = sx.run_twins(base.MinuteData(f), info, sched, slip=1)
    assert len(e.trades) == 2 and all(t["exit_reason"].startswith("TARGET") for t in e.trades)
    assert e.decisions[-1]["disposition"] == "DAILY_TRADE_CAP"
    assert sx.audit_trades(e) == []


def test_twin_schedule_is_deterministic_and_matched():
    sessions = [f"2024-02-{d:02d}" for d in range(1, 29)]
    regimes = {s: {"regime": 10.0 + (k % 3), "tercile": k % 3} for k, s in enumerate(sessions)}
    trades = [{"session": sessions[5], "signal_time": "x", "end_minute": 600, "risk_points": 4.0, "planned_r": 1.5}]
    a, rows = sx.twin_schedule(trades, regimes, sessions, seed=1)
    b, _ = sx.twin_schedule(trades, regimes, sessions, seed=1)
    assert a == b and len(a) == 1
    (day, minute), (dist, r) = next(iter(a.items()))
    assert day != sessions[5] and regimes[day]["tercile"] == regimes[sessions[5]]["tercile"]
    assert 570 <= minute - 30 <= 600 <= minute + 30 and r == 1.5


def test_regime_table_uses_only_earlier_sessions():
    ranges = [(f"d{k:03d}", float(k)) for k in range(60)]
    t = sx.regime_table(ranges)
    assert t["d013"]["regime"] is None and t["d014"]["regime"] == pytest.approx(np.mean(range(14)))
    changed = sx.regime_table(ranges[:40] + [(d, 999.0) for d, _ in ranges[40:]])
    assert all(t[f"d{k:03d}"] == changed[f"d{k:03d}"] for k in range(41))


def test_end_to_end_engine_matches_census_and_audits_clean():
    days = [f"2024-03-{d:02d}" for d in (4, 5, 6, 7, 8, 11, 12, 13)]
    frame = random_sessions(days, seed=11)
    lv = {}
    for d in days:
        g = frame[frame.session_end_date == d]
        o = float(g.open.iloc[0])
        lv[d] = {"sell": {"PDL": o - 1.0, "ASIA_LOW": o - 2.5}, "buy": {"PDH": o + 3.0, "ASIA_HIGH": o + 6.0}}
    data = base.MinuteData(frame)
    info = {"evaluation_sessions": days, "roll_sessions": []}
    total = 0
    for arm in ("A", "B"):
        blind = [r for r in sx.census(data, info, lv, {}, arm) if r["status"] == "SIGNAL"]
        for slip in (1, 3):
            e = sx.run_arm(data, info, lv, {}, arm, slip=slip)
            assert [(d["signal_time"], d["stop"], d["limit"]) for d in e.decisions] == \
                   [(pd.Timestamp(r["iso_end"]).isoformat(), r["stop"], r["limit"]) for r in blind]
            assert sx.audit_trades(e) == []
            total += len(e.trades)
    assert total > 0
