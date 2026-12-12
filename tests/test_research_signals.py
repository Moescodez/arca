"""Signals must follow the written specification. Synthetic bars only, no market data."""
import numpy as np
import pandas as pd
import pytest

from src.backtest import research_signals as signals
from src.backtest import research_workbench as w

DAY = "2025-05-09"
OPEN_ET = pd.Timestamp(f"{DAY} 09:30", tz="America/New_York")


def config(family, tf=15):
    return {"id": "spec", "family": family, "tf": tf, "exit": "2R", "reward_risk": 2, "htf": True}


def flat_bar(end, day=DAY, price=100.0):
    """A bar that triggers no family: inside the range, no support touch, no EMA touch."""
    return {"session_end_date": day, "selected_contract": "MNQM5", "bar_end_et": end, "open": price, "high": price + 1,
            "low": price - 1, "close": price + .5, "ema20": price - 5, "support": price - 20, "resistance": price + 20,
            "structure_long": True, "structure_short": False, "trend": 1, "volume": 1000.}


def session(tf=15, day=DAY, count=26):
    start = pd.Timestamp(f"{day} 09:30", tz="America/New_York")
    return [flat_bar(start + pd.Timedelta(minutes=tf * (n + 1)), day) for n in range(count)]


def minutes(day=DAY, high=102.0, low=98.0):
    start = pd.Timestamp(f"{day} 09:30", tz="America/New_York")
    return pd.DataFrame({"session_end_date": [day] * 15, "bar_start_et": [start + pd.Timedelta(minutes=n) for n in range(15)],
                         "high": [high] * 15, "low": [low] * 15})


def info(*days):
    return {"evaluation_sessions": list(days) or [DAY]}


def at(bars, clock, tf=15):
    hour, minute = clock.split(":")
    return next(b for b in bars if b["bar_end_et"].hour == int(hour) and b["bar_end_et"].minute == int(minute))


def reclaim_at(bar):
    bar.update(support=100.0, open=100.25, low=99.5, high=101.0, close=100.75)


def run(fn, family, bars, tf=15, minute=None, days=None):
    return fn(config(family, tf), minutes() if minute is None else minute, pd.DataFrame(bars), info(*(days or [])))


def test_reclaim_on_the_bar_ending_1000_is_a_signal():
    bars = session()
    reclaim_at(at(bars, "10:00"))
    rows = run(signals.signals, "STRUCTURE_RECLAIM", bars)
    assert [r["signal_time"][11:16] for r in rows] == ["10:00"]
    assert rows[0]["stop"] == 99.25 and rows[0]["limit"] == 101.0 and rows[0]["direction"] == 1


def test_the_frozen_version_misses_that_bar_which_is_the_defect_being_corrected():
    bars = session()
    reclaim_at(at(bars, "10:00"))
    assert run(w.signals, "STRUCTURE_RECLAIM", bars) == []


@pytest.mark.parametrize("clock,tf,expected", [("09:45", 5, False), ("09:50", 5, True), ("11:30", 5, True), ("11:35", 5, False),
                                               ("09:45", 15, False), ("10:00", 15, True), ("11:30", 15, True), ("11:45", 15, False)])
def test_signals_close_from_0950_through_1130_inclusive(clock, tf, expected):
    bars = session(tf=tf, count=30)
    reclaim_at(at(bars, clock))
    assert bool(run(signals.signals, "STRUCTURE_RECLAIM", bars, tf)) is expected


def test_pullback_at_1000_stops_below_the_previous_session_bar():
    earlier = session(day="2025-05-08")
    earlier[-1]["low"] = 90.0
    bars = session()
    bars[0]["close"] = 101.0
    bars[0]["ema20"] = 100.0
    at(bars, "10:00").update(ema20=100.0, open=100.25, low=99.5, high=101.0, close=100.75, support=80.0)
    rows = run(signals.signals, "TREND_PULLBACK", earlier + bars, days=[DAY])
    assert [r["signal_time"][11:16] for r in rows] == ["10:00"]
    assert rows[0]["stop"] == 79.75
    at(bars, "10:00")["support"] = 95.0
    assert run(signals.signals, "TREND_PULLBACK", earlier + bars, days=[DAY])[0]["stop"] == 89.75


def test_opening_range_breakout_at_1000_arms_a_later_retest():
    bars = session()
    bars[0].update(close=101.0)
    at(bars, "10:00").update(open=101.5, high=103.0, low=101.25, close=102.5)
    at(bars, "10:15").update(open=102.1, high=103.0, low=101.75, close=102.5, support=95.0)
    rows = run(signals.signals, "OR_RETEST", bars)
    assert [r["signal_time"][11:16] for r in rows] == ["10:15"]
    assert rows[0]["stop"] == 94.75
    assert run(w.signals, "OR_RETEST", bars) == []


@pytest.mark.parametrize("field,value", [("trend", -1), ("trend", 0), ("structure_long", False), ("volume", 0.)])
def test_filters_still_reject_at_1000(field, value):
    bars = session()
    reclaim_at(at(bars, "10:00"))
    at(bars, "10:00")[field] = value
    assert run(signals.signals, "STRUCTURE_RECLAIM", bars) == []


def test_short_reclaim_is_the_mirror():
    bars = session()
    at(bars, "10:00").update(resistance=100.0, open=99.75, high=100.5, low=99.0, close=99.25, trend=-1,
                             structure_long=False, structure_short=True)
    rows = run(signals.signals, "STRUCTURE_RECLAIM", bars)
    assert rows[0]["direction"] == -1 and rows[0]["stop"] == 100.75 and rows[0]["limit"] == 99.0


@pytest.mark.parametrize("family", w.FAMILIES)
def test_five_minute_signals_match_the_frozen_version(family):
    """The defect only reaches 15-minute bars, so 5-minute output must not change."""
    rng = np.random.default_rng(7)
    bars = session(tf=5, count=78)
    previous = 100.0
    for bar in bars:
        step = float(rng.normal(0, 1))
        bar.update(open=previous, close=previous + step, high=max(previous, previous + step) + .5,
                   low=min(previous, previous + step) - .5, ema20=100.0, support=99.0, resistance=101.0,
                   structure_long=True, structure_short=True, trend=int(np.sign(step)) or 1)
        previous += step
    assert run(signals.signals, family, bars, 5) == run(w.signals, family, bars, 5)
