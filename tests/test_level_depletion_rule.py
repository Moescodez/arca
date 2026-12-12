"""LEVEL-DEPLETION feasibility gate: synthetic tests of the tracker and of R-TOUCH-LIMIT-v1 on replay_resting_limit_v2.
No market data. Proves the verified engine executes the exact order the strategy specifies before any historical run."""
import pandas as pd
import pytest

from src.backtest import replay_engine as engine
from src.backtest import replay_resting_limit as resting
from src.research.level_depletion import NQ, LevelTouchRules, LevelTracker, rule_config

DAY1, DAY2 = "2025-04-01", "2025-04-02"


def session(day, overrides=None, base=100.0):
    """390 minutes at `base` with high/low +-0.5; overrides {"HH:MM": (o, h, l, c)}."""
    rows, start = [], pd.Timestamp(f"{day} 09:30", tz="America/New_York")
    overrides = overrides or {}
    for k in range(390):
        t = start + pd.Timedelta(minutes=k)
        o = h = l = c = None
        if t.strftime("%H:%M") in overrides:
            o, h, l, c = overrides[t.strftime("%H:%M")]
        else:
            o, c = base, base
            h, l = base + .5, base - .5
        rows.append({"open": o, "high": h, "low": l, "close": c, "volume": 10000.0, "session_end_date": day,
                     "selected_contract": "MNQM5", "bar_start_utc": t.tz_convert("UTC"), "bar_start_et": t, "instrument": "MNQ"})
    return rows


def hold(o, start, end, price):
    """Keep price flat at `price` (+-0.25) for minutes start..end inclusive ("HH:MM"), so a path does not snap back."""
    t, stop = pd.Timestamp(f"2000-01-01 {start}"), pd.Timestamp(f"2000-01-01 {end}")
    while t <= stop:
        o.setdefault(t.strftime("%H:%M"), (price, price + .25, price - .25, price))
        t += pd.Timedelta(minutes=1)
    return o


def frame(day2_overrides, day1_high=105.0):
    d1 = session(DAY1, {"12:00": (100.0, day1_high, 99.5, 100.0)})
    return pd.DataFrame(d1 + session(DAY2, day2_overrides))


def run(f, condition="ALL", slip=1):
    data = engine.MinuteData(f)
    info = {"evaluation_sessions": [DAY2], "warmup_sessions": [DAY1], "roll_sessions": []}
    e = resting.RestingLimitV2Engine(data, rule_config(condition), info, product="MNQ", slip=slip, strategy_cls=LevelTouchRules,
                                     retain_events=True)
    e.run()
    return e


def touch_bar():
    return {"10:29": (100.0, 100.5, 99.5, 100.0), "10:30": (100.0, 105.0, 100.0, 104.75)}   # PDH 105 touched from below


def signal_of(e):
    return [x for x in e.decisions if x["disposition"] != "SAME_BAR_REENTRY_BLOCKED"][0]


def test_marketable_limit_fills_at_open_plus_slippage_and_hits_2r_target():
    o = touch_bar()
    o["10:31"] = (104.75, 104.75, 104.5, 104.75)       # opens below the limit: AT_OPEN fill at open + 1 tick
    o["10:40"] = (104.75, 110.0, 104.75, 109.0)        # runs through the target
    e = run(frame(hold(o, "10:32", "10:39", 104.75)))
    s = signal_of(e)
    assert s["direction"] == 1 and s["limit"] > 105.0 and s["stop"] < 105.0
    t = e.trades[0]
    assert t["entry"] == 105.0 and t["fill_kind"] == "AT_OPEN"
    risk = t["entry"] - s["stop"]
    assert t["exit_reason"].startswith("TARGET") and abs(t["exit"] - (t["entry"] + 2 * risk)) <= .25
    assert t["net_pnl"] == pytest.approx((t["exit"] - t["entry"]) * 2 * t["quantity"] - 1.22 * t["quantity"], abs=1e-6)


def test_order_expires_after_one_minute_when_price_has_run_beyond_the_limit():
    o = touch_bar()
    o["10:31"] = (106.5, 107.0, 106.0, 106.75)          # never trades back to limit - 1 tick
    e = run(frame(o))
    assert not e.trades
    assert signal_of(e)["disposition"] == "LIMIT_EXPIRED"


def test_resting_limit_fills_at_the_limit_when_traded_through_inside_the_minute():
    o = touch_bar()
    o["10:31"] = (106.5, 106.5, 104.0, 104.5)           # opens above, trades back through the limit
    o["10:45"] = (104.5, 112.0, 104.5, 111.0)
    e = run(frame(hold(o, "10:32", "10:44", 104.75)))
    s, t = signal_of(e), e.trades[0]
    assert t["fill_kind"] == "THROUGH" and t["entry"] == s["limit"]


def test_stop_and_target_in_one_minute_assume_the_stop():
    o = touch_bar()
    o["10:31"] = (104.75, 104.75, 104.5, 104.75)
    o["10:35"] = (105.0, 112.0, 90.0, 100.0)            # both inside one minute
    e = run(frame(hold(o, "10:32", "10:34", 104.9)))
    t = e.trades[0]
    assert t["exit_reason"] == "STOP"
    assert any(ev.get("code") == "AMBIGUOUS_STOP_TARGET_SAME_MINUTE" for ev in e.events)


def test_gap_through_the_stop_is_booked_as_a_loss_not_cancelled():
    o = touch_bar()
    o["10:31"] = (103.0, 103.0, 102.0, 102.5)           # opens below the stop; the limit is marketable, so it fills
    e = run(frame(o))
    t = e.trades[0]
    assert t["net_pnl"] < 0
    assert any(ev.get("code") == "FILL_THROUGH_STOP" for ev in e.events)


def test_support_side_is_a_short_with_mirrored_order():
    d1 = session(DAY1, {"12:00": (100.0, 100.5, 95.0, 100.0)})          # PDL 95
    o = {"10:29": (100.0, 100.5, 99.5, 100.0), "10:30": (100.0, 100.0, 95.0, 95.25),
         "10:31": (95.25, 95.5, 95.25, 95.25), "10:40": (95.25, 95.25, 89.0, 90.0)}
    e = run(pd.DataFrame(d1 + session(DAY2, hold(o, "10:32", "10:39", 95.25))))
    s, t = signal_of(e), e.trades[0]
    assert s["direction"] == -1 and s["limit"] < 95.0 < s["stop"]
    assert t["entry"] == 95.0 and t["exit_reason"].startswith("TARGET")


def _events(f):
    data = engine.MinuteData(f)
    tr, out = LevelTracker(NQ), []
    for i in range(data.n):
        out += [(i, ev) for ev in tr.on_minute(data.bar(i))]
    return out


def test_tracker_is_prefix_invariant():
    o = touch_bar()
    o.update({"11:00": (100.0, 105.0, 100.0, 104.8), "13:00": (100.0, 105.1, 100.0, 104.9)})
    f = frame(o)
    full = _events(f)
    for cut in (420, 500, 600, 700):
        assert _events(f.iloc[:cut].reset_index(drop=True)) == [x for x in full if x[0] < cut]


def test_rearm_needs_retreat_and_five_minutes_and_retirement_stops_counting():
    # chop at the level without retreating: one touch only
    chop = {f"10:{m:02d}": (104.6, 105.0, 104.5, 104.6) for m in range(30, 40)}
    chop["10:29"] = (100.0, 100.5, 99.5, 100.0)
    chop["10:30"] = (100.0, 105.0, 100.0, 104.6)
    ev = [e for _, e in _events(frame(chop)) if e["session"] == DAY2 and e["level"] == "PDH"]
    assert [e["k"] for e in ev] == [1]
    # retreat 0.5 ATR, wait 5 minutes, come back: k = 2
    o = touch_bar()
    o.update({"10:31": (104.0, 104.0, 100.0, 100.0), "11:00": (100.0, 105.0, 100.0, 104.8)})
    ev = [e for _, e in _events(frame(o)) if e["session"] == DAY2 and e["level"] == "PDH"]
    assert [e["k"] for e in ev] == [1, 2] and ev[1]["minutes_since_prev_touch"] == 30
    # a 5-minute close 0.25 ATR beyond retires the level: the breakout bar is touch 2 (10:44); nothing at 11:00
    o = touch_bar()
    o.update({"10:31": (104.0, 104.0, 100.0, 100.0), "10:44": (100.0, 106.5, 100.0, 106.5),
              "10:45": (100.0, 100.5, 99.5, 100.0), "11:00": (100.0, 105.0, 100.0, 104.8)})
    ev = [e for _, e in _events(frame(o)) if e["session"] == DAY2 and e["level"] == "PDH"]
    assert [(e["k"], e["minute"]) for e in ev] == [(1, 630), (2, 644)]
