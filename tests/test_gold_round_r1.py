"""R1 round-number rejection (GOLD-ROUND-NUMBER-SPEC-v1): synthetic minutes only. No MGC price is read."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.gold import replay_gold as rg, round_rules as rr, round_spec as rs

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("round_r1_independent_t", ROOT / "scripts/gold/round_r1_independent.py")
IND = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(IND)
RULES = {"spacing": rs.SPACING_USD, "window_start": rs.WINDOW_START_ET, "window_end": rs.WINDOW_END_ET, "shallow": rs.SHALLOW_ATR,
         "reject": rs.REJECT_ATR, "stop": rs.STOP_ATR, "hold": rs.HOLD_MINUTES, "risk_cap": rs.RISK_CAP_USD}


def _r(x):
    return round(round(x * 10) / 10, 1)


def synthetic(seed=7, sessions=36, drop=0.004, start=3000.0, sd=0.55, plant=True):
    """Random-walk MGC-like minutes, 18:00 ET prior day to 16:59 ET, weekdays, one contract, a few dropped minutes.
    In evaluation sessions an approach-and-reject shape is planted at the nearer round level, so every path type is exercised."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2025-01-02", periods=sessions)
    rows, px = [], start
    for n, day in enumerate(days):
        s = str(day.date())
        first = pd.Timestamp(f"{(day - pd.Timedelta(days=1)).date()} 18:00", tz="America/New_York")
        stamps = [first + pd.Timedelta(minutes=k) for k in range(23 * 60)]
        stamps = [t for t in stamps if t.hour != 17]
        at = int(rng.integers(0, 60)) * 5 + 4 * 60 if plant and n >= 20 else None   # a 5-minute boundary between 04:00 and 09:00 ET
        plant_k = next((k for k, t in enumerate(stamps) if t.hour * 60 + t.minute == at and t.date() == day.date()), None) if at else None
        bars, hi, lo = [], -1e9, 1e9
        k, drift, drift_left = 0, 0.0, 0
        while k < len(stamps):
            if plant_k is not None and k == plant_k:
                up, dn = (int(hi * 100) // 5000 + 1) * 50.0, (-(-int(lo * 100) // 5000) - 1) * 50.0
                short = (up - px) <= (px - dn)
                L, d = (up, -1) if short else (dn, 1)
                path = [px + (L + 2 * d - px) * (j + 1) / 5 for j in range(5)]           # approach, staying 2 short of L
                for j, c in enumerate(path):
                    o = px if j == 0 else path[j - 1]
                    bars.append((stamps[k + j], _r(o), _r(max(o, c) + 0.1 * (d == 1) + 0.0), _r(min(o, c) - 0.1 * (d == -1)), _r(c)))
                shape = [(L + 2 * d, L - 0.5 * d, L + 1.5 * d), (L + 1.5 * d, L + 1.4 * d, L + 3 * d), (L + 3 * d, L + 2.9 * d, L + 4 * d),
                         (L + 4 * d, L + 3.9 * d, L + 5 * d), (L + 5 * d, L + 4.9 * d, L + 6 * d)]
                for j, (o, extreme, c) in enumerate(shape):
                    hh, ll = (max(o, c, extreme), min(o, c) - 0.1) if d == -1 else (max(o, c) + 0.1, min(o, c, extreme))
                    bars.append((stamps[k + 5 + j], _r(o), _r(hh), _r(ll), _r(c)))
                px = L + 6 * d
                k += 10
                drift, drift_left = d * float(rng.choice([1.2, -1.2, 0.0])) * sd, 120
                continue
            o = px
            c = _r(o + (drift if drift_left > 0 else 0.0) + rng.normal(0, sd))
            drift_left -= 1
            h = _r(max(o, c) + abs(_r(rng.normal(0, sd / 2))))
            low = _r(min(o, c) - abs(_r(rng.normal(0, sd / 2))))
            bars.append((stamps[k], _r(o), h, low, c))
            px, k = c, k + 1
            hi, lo = max(hi, h), min(lo, low)
        for ts, o, h, low, c in bars:
            if rng.random() < drop:
                continue
            rows.append({"ts_ns": ts.tz_convert("UTC").value, "session": s, "contract": "MGCJ5", "open": o, "high": max(h, o, c),
                         "low": min(low, o, c), "close": c, "volume": float(rng.integers(200, 800))})
    frame = pd.DataFrame(rows)
    return frame, [str(d.date()) for d in days][20:]


def ledger(trades):
    return [(t["entry_time"], t["exit_time"], t["entry"], t["exit"], t["exit_reason"], t["quantity"], round(t["net_pnl"], 6)) for t in trades]


def test_levels_are_the_next_grid_price_beyond_the_session_range():
    assert rr.level_above(3049.8, 0.0) == 3050.0 and rr.level_above(3049.95, 0.0) == 3100.0
    assert rr.level_below(3050.2, 0.0) == 3050.0 and rr.level_below(3050.05, 0.0) == 3000.0
    assert rr.level_above(3049.8, 12.3) == 3062.3 and rr.level_below(3049.8, 12.3) == 3012.3


def test_a_shallow_rejection_qualifies_and_a_sweep_or_weak_close_does_not():
    atr = 60.0                                                            # shallow 6.0, reject 3.0
    bar = {"open": 3046.0, "high": 3051.0, "low": 3044.0, "close": 3046.0}
    assert rr.setup(bar, 3045.0, 3000.0, atr, 0.0) == (-1, 3050.0)
    assert rr.setup({**bar, "high": 3056.1}, 3045.0, 3000.0, atr, 0.0) == (0, None)      # deeper than 0.10 ATR: a sweep, excluded
    assert rr.setup({**bar, "close": 3047.1}, 3045.0, 3000.0, atr, 0.0) == (0, None)     # not closed 0.05 ATR back
    assert rr.setup({**bar, "high": 3049.8}, 3045.0, 3000.0, atr, 0.0) == (0, None)      # never reached L - 1 tick
    assert rr.setup({**bar, "open": 3050.0}, 3045.0, 3000.0, atr, 0.0) == (0, None)      # did not approach from below
    up = {"open": 3004.0, "high": 3006.0, "low": 2999.0, "close": 3004.0}
    assert rr.setup(up, 3080.0, 3005.0, atr, 0.0) == (1, 3000.0)


def test_placebo_offsets_are_frozen_non_round_and_unique():
    offs = rs.placebo_offsets()
    assert offs == rs.SPEC["benchmark"]["offsets"] and len(offs) == len(set(offs)) == 99
    assert all(0 <= x < 50 and min(x % 5, 5 - x % 5) >= 1.0 - 1e-9 and abs(x * 10 - round(x * 10)) < 1e-9 for x in offs)
    assert rs.spec_sha256() == rs.spec_sha256()


@pytest.mark.parametrize("seed", [3, 11])
def test_engine_and_independent_implementation_agree_trade_for_trade(seed):
    frame, evaluation = synthetic(seed)
    data = rg.GoldMinuteData(frame)
    snap = IND.Snapshot(frame)
    total = 0
    for target, offset in ((2.0, 0.0), (1.5, 0.0), (2.5, 0.0), (2.0, rs.placebo_offsets()[0])):
        eng = rr.RoundEngine(data, evaluation, rr.RoundRule(target, offset), "TEST").run()
        mine, _ = IND.run(snap, evaluation, RULES, target, offset)
        assert ledger(eng.trades) == ledger(mine)
        again = rr.RoundEngine(data, evaluation, rr.RoundRule(target, offset), "TEST").run()
        assert again.chain == eng.chain
        total += len(mine)
    assert total > 0


def test_a_signal_never_depends_on_later_minutes():
    frame, evaluation = synthetic(5, sessions=40)
    eng = rr.RoundEngine(rg.GoldMinuteData(frame), evaluation, rr.RoundRule(), "TEST").run()
    assert eng.trades, "the synthetic path should produce at least one trade"
    t = eng.trades[0]
    cut = pd.Timestamp(t["signal_time"]).tz_convert("UTC").value
    later = frame.ts_ns >= cut
    moved = frame.copy()
    moved.loc[later & (moved.session == t["session"]), ["open", "high", "low", "close"]] += 37.0   # rewrite the future
    again = rr.RoundEngine(rg.GoldMinuteData(moved), evaluation, rr.RoundRule(), "TEST").run()
    first = [x for x in again.decisions if x["session"] == t["session"]][0]
    orig = [x for x in eng.decisions if x["session"] == t["session"]][0]
    assert (first["signal_time"], first["direction"], first["stop"]) == (orig["signal_time"], orig["direction"], orig["stop"])


def test_evaluation_skips_warmup_and_signals_only_in_the_window():
    frame, evaluation = synthetic(9)
    eng = rr.RoundEngine(rg.GoldMinuteData(frame), evaluation, rr.RoundRule(), "TEST").run()
    for d in eng.decisions:
        hhmm = pd.Timestamp(d["signal_time"]).strftime("%H:%M")
        assert d["session"] in evaluation and "03:05" <= hhmm <= "12:00"
