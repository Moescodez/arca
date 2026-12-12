"""TF-M3-VWAP-STRETCH-v1 on synthetic bars: causal trigger, right side, right stop, engine fills, matched random marks."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import run_m3_vwap_stretch_pilot as pilot  # noqa: E402


def frame(days=16, stretch_day=None, after=0.0):
    """Flat sessions at 100 with a 1.00 range, so ATR14 is 1.00. On stretch_day price sits at 99 from 10:00 to 10:30, then moves by `after`."""
    rows, dates = [], pd.bdate_range("2030-01-07", periods=days)
    for d in dates:
        t = pd.date_range(d + pd.Timedelta(hours=9, minutes=30), periods=390, freq="min", tz="America/New_York")
        close = np.full(390, 100.0)
        if stretch_day is not None and d == dates[stretch_day]:
            close[30:61] = 99.0
            close[61:] = 99.0 + after
        o = np.r_[100.0, close[:-1]]
        high, low = np.maximum(o, close) + .01, np.minimum(o, close) - .01
        high[0], low[0] = 100.5, 99.5  # gives every session a 1.00 range
        rows.append(pd.DataFrame({"open": o, "high": high, "low": low, "close": close, "volume": 1e6, "session_end_date": d.strftime("%Y-%m-%d"),
                                  "selected_contract": "SYN", "roll_event": False, "bar_start_et": t, "bar_start_utc": t.tz_convert("UTC"), "instrument": "SYN"}))
    return pd.concat(rows, ignore_index=True)


def run_synthetic(f, slip=1, **kwargs):
    days = sorted(f.session_end_date.unique())
    info = {"evaluation_sessions": days[14:], "roll_sessions": []}
    return pilot.replay(f, info, "SYN", slip, pilot.strategy(**kwargs))


def test_trigger_is_causal_sided_and_stopped_at_quarter_atr():
    f = frame(stretch_day=15)
    _, _, emitted = run_synthetic(f)
    assert len(emitted) >= 1
    s = emitted[0]
    assert s["signal_time"].endswith("10:30:00-05:00") and s["direction"] == 1  # below VWAP, so long toward it
    assert abs(s["atr"] - 1.0) < .05 and s["z"] <= -.5
    assert abs(s["stop"] - (99.0 - .25 * s["atr"])) <= .01 + 1e-9
    day = f[f.session_end_date == s["session"]].iloc[:60]
    vwap = ((day.high + day.low + day.close) / 3 * day.volume).sum() / day.volume.sum()
    assert abs(vwap - s["vwap"]) < 1e-9  # only bars through the one closing at 10:30


def test_no_signal_without_fourteen_sessions_of_atr():
    _, _, emitted = run_synthetic(frame(days=16, stretch_day=13))  # session 14 has only 13 prior ranges... and is warm-up
    assert emitted == []


def test_reversion_reaches_the_2r_target_and_a_continuation_stops_out():
    trades, _, _ = run_synthetic(frame(stretch_day=15, after=1.0))
    assert trades and trades[0]["exit_reason"].startswith("TARGET") and trades[0]["net_pnl"] > 0
    trades, _, _ = run_synthetic(frame(stretch_day=15, after=-1.0))
    assert trades and "STOP" in trades[0]["exit_reason"] and trades[0]["net_pnl"] < 0


def test_random_plan_keeps_sessions_counts_and_directions():
    signals = [{"session": "a", "direction": 1}, {"session": "a", "direction": -1}, {"session": "b", "direction": 1}]
    plan = pilot.random_plan(signals, np.random.default_rng(1))
    assert sorted((k[0], d) for k, d in plan.items()) == [("a", -1), ("a", 1), ("b", 1)]
    assert all(k[1] in pilot.MARK_STARTS for k in plan)


def test_decision_needs_every_check():
    base = {"pooled_primary": {"slip1": {"trades": 80, "net": 500., "total_r": 3., "net_without_top_5pct": 100.}, "slip3": {"net": 50.},
                               "by_window_net_slip1": {"H": 300., "E": 200.}}, "random": {"p_one_sided": .03}}
    assert pilot.decide(base)["verdict"] == "FURTHER_TESTING_JUSTIFIED"
    base["random"]["p_one_sided"] = .2
    assert pilot.decide(base)["verdict"] == "NO_SUPPORTED_EDGE"
    base["pooled_primary"]["slip1"]["trades"] = 59
    assert pilot.decide(base)["verdict"] == "INSUFFICIENT_EVIDENCE"


def test_summary_strips_the_best_five_percent():
    trades = [{"net_pnl": x, "net_r": x / 100, "session": str(i), "direction": 1} for i, x in enumerate([1000] + [-10] * 19)]
    s = pilot.summary(trades)
    assert s["top_5pct_trades"] == 1 and s["net_without_top_5pct"] == -190 and s["net"] == 810
