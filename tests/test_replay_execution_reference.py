"""Fills checked three ways: hand arithmetic, an independent reference, and the engines.

Synthetic data only. None of this shows that a fill could have happened in a real market.
Hand-calculated figures are written out in the comments, so they can be checked by eye.
"""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "reference"))
import fill_reference as ref  # noqa: E402

from src.backtest import replay_engine as R  # noqa: E402
from src.backtest import replay_resting_limit as RL  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402

DAY, NEXT_DAY = "2025-04-14", "2025-04-15"
OPEN_EPOCH = {DAY: 1744637400, NEXT_DAY: 1744723800}  # 09:30 New York, EDT
CONFIG = {"id": "SYNTH-5m-2R", "family": "TREND_PULLBACK", "tf": 5, "exit": "2R", "reward_risk": 2, "htf": True}
IOC, RESTING = R.ReplayEngine, RL.RestingLimitEngine


def stamp(day, minute):
    return f"{day}T{minute // 60:02d}:{minute % 60:02d}:00-04:00"


def synthetic_data(bars_by_day):
    """Real MinuteData fields without pandas, for speed. bars_by_day maps a day to (open, high, low, close, volume) rows from 09:30."""
    data = R.MinuteData.__new__(R.MinuteData)
    fields = {"start_utc": [], "display": [], "session": [], "contract": [], "minute": [], "iso_et": [], "iso_end": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    for day, rows in bars_by_day.items():
        for i, (o, h, l, c, v) in enumerate(rows):
            minute = R.OPENING_MINUTE + i
            for key, value in zip(fields, (OPEN_EPOCH[day] + i * 60, OPEN_EPOCH[day] + i * 60 - 14400, day, "SYNTH", minute, stamp(day, minute), stamp(day, minute + 1), o, h, l, c, v)):
                fields[key].append(value)
    for key, value in fields.items():
        setattr(data, key, value)
    data.instrument, data.n, data.gaps = "SYNTH", len(fields["start_utc"]), {}
    data.session_start = {}
    for i, day in enumerate(data.session):
        data.session_start.setdefault(day, i)
    return data


def scripted(script):
    class Scripted(R.RegisteredRules):
        def on_minute(self, m, emit):
            item = script.get((m.session, m.et_minute + 1))
            if item is None:
                return None
            d, stop, limit, volume = item
            return {"config": self.config["id"], "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et, "direction": d, "signal_close": m.close, "stop": stop, "limit": limit,
                    "prior5_volume": float(volume), "htf_aligned": True, "signal_eligible": True, "reason": "ELIGIBLE", "setup": "SCRIPTED", "volatility_regime": "UNCLASSIFIED", "atr": 0.}
    return Scripted


TEN_AM = 600


def session(path, flat, signal_minute=TEN_AM, volume=5000):
    """A full session flat at `flat`, with `path` (open, high, low, close) placed from the signal minute onward."""
    rows = [(flat, flat, flat, flat, volume)] * 390
    start = signal_minute - R.OPENING_MINUTE
    for i, bar in enumerate(path):
        rows[start + i] = (*bar, volume)
    tail = path[-1][3] if path else flat
    for i in range(start + len(path), 390):
        rows[i] = (tail, tail, tail, tail, volume)
    return rows


def run(engine, path, signal=(1, 19990.0, 20000.25, 5000), slip=1, flat=20000.0, product="MNQ", config=CONFIG):
    data = synthetic_data({DAY: session(path, flat)})
    info = {"evaluation_sessions": [DAY], "roll_sessions": []}
    return engine(data, config, info, product=product, slip=slip, strategy_cls=scripted({(DAY, TEN_AM): signal}), retain_events=True).run()


def codes(trade):
    return [u["code"] for u in trade["uncertainty"]]


# Hand-calculated scenarios. Long at limit 20000.25, stop 19990.00. Sizing for all of them:
# (10.25 + 0.75 points) x $2 + $1.22 = $23.22 a contract. $250 / $23.22 = 10.77, so 10 contracts. Fees $12.20.


def test_ioc_fills_next_minute_open_plus_one_tick_with_target_from_the_fill():
    # Entry 20000 + 0.25. Risk 10.25. Target 20000.25 + 20.50 = 20020.75. Through at 20021.
    # Gross 20.50 x $2 x 10 = $410. Net $397.80.
    t = run(IOC, [(20000, 20000, 20000, 20000), (20010, 20021, 20010, 20020)]).trades[0]
    assert (t["entry"], t["target"], t["exit"], t["exit_reason"], t["quantity"]) == (20000.25, 20020.75, 20020.75, "TARGET_2R", 10)
    assert t["gross_pnl"] == 410.0 and t["fees"] == pytest.approx(12.2) and t["net_pnl"] == pytest.approx(397.8)
    assert t["entry_time"] == stamp(DAY, TEN_AM), "The signal bar closes at 10:00, so its first possible fill is the 10:00 open"


def test_no_fill_is_possible_inside_the_signal_bar():
    rows = session([(20000, 20000, 20000, 20000)], 20000.0)
    rows[TEN_AM - R.OPENING_MINUTE - 1] = (20000, 20000, 19000, 20000, 5000)  # The signal minute itself crashes through the stop.
    engine = IOC(synthetic_data({DAY: rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted({(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000)})).run()
    assert engine.trades[0]["entry_time"] == stamp(DAY, TEN_AM) and engine.trades[0]["exit_reason"] == "FORCED_FLAT_1545"


def test_ioc_cancels_when_slippage_alone_breaks_the_limit_and_resting_does_not():
    # Open exactly at the limit. IOC prices 20000.50, beyond 20000.25, so it cancels.
    # A resting limit is marketable and cannot fill worse than its limit, so 20000.25.
    path = [(20000.25, 20001, 20000, 20000.5)]
    ioc = run(IOC, path)
    assert not ioc.trades and ioc.decisions[0]["disposition"] == "IOC_PRICE_LIMIT_NOT_FILLED"
    assert run(RESTING, path).trades[0]["entry"] == 20000.25


def test_three_tick_stress_cancels_ioc_entries_but_prices_resting_ones():
    # Open 20000. IOC at 3 ticks prices 20000.75 and cancels. This is why IOC stress runs show few fills.
    # Resting caps at 20000.25. A stop then fills at 19990 - 0.75 = 19989.25.
    # Loss 11.00 x $2 x 10 = $220, plus $12.20 = $232.20. The three-tick sizing reserve covers exactly this.
    path = [(20000, 20000, 20000, 20000), (19995, 19995, 19985, 19988)]
    assert not run(IOC, path, slip=3).trades
    t = run(RESTING, path, slip=3).trades[0]
    assert (t["entry"], t["exit"], t["exit_reason"]) == (20000.25, 19989.25, "STOP") and t["net_pnl"] == pytest.approx(-232.2)
    assert t["initial_risk_usd"] == pytest.approx(232.2)


def test_better_open_improves_only_as_far_as_the_ticks_allow():
    # Open 19999, 1 tick: 19999.25. Risk 9.25. Target 19999.25 + 18.50 = 20017.75.
    for engine in (IOC, RESTING):
        t = run(engine, [(19999, 19999, 19999, 19999), (20015, 20018, 20015, 20016)]).trades[0]
        assert (t["entry"], t["target"], t["exit"]) == (19999.25, 20017.75, 20017.75)


def test_open_through_the_stop_is_a_cancel_for_ioc_and_a_recorded_loss_for_resting():
    # Open 19985. IOC would price 19985.25, below the stop, so cancels.
    # Resting fills at 19985.25, then the stop is already through: exit 19985 - 0.25 = 19984.75.
    # Loss 0.50 x $2 x 10 = $10, plus $12.20 = $22.20.
    path = [(19985, 19985, 19985, 19985)]
    assert run(IOC, path).decisions[0]["disposition"] == "GAP_INVALIDATED_STOP"
    t = run(RESTING, path).trades[0]
    assert (t["entry"], t["exit"], t["exit_reason"]) == (19985.25, 19984.75, "GAP_STOP") and t["net_pnl"] == pytest.approx(-22.2)
    assert "FILL_THROUGH_STOP" in codes(t)


def test_resting_limit_waits_and_fills_at_the_limit_only_on_a_trade_through():
    # Opens above the limit. 10:00 touches 20000.25 and no fill, flagged. 10:01 trades 20000.00, one tick through: fill at 20000.25, no slippage.
    # Risk 10.25, target 20020.75.
    engine = run(RESTING, [(20002, 20003, 20000.25, 20002), (20002, 20003, 20000, 20002), (20002, 20002, 20002, 20002)])
    t = engine.trades[0]
    assert t["entry"] == 20000.25 and t["entry_time"] == stamp(DAY, TEN_AM + 1) and t["target"] == 20020.75
    assert any(e["type"] == "EXECUTION_UNCERTAIN" and e["code"] == "LIMIT_TOUCHED_NOT_TRADED_THROUGH" for e in engine.events)


def test_ioc_misses_the_same_pullback_that_the_resting_limit_catches():
    # The IOC checks only the 10:00 open, above the limit. This is the semantic behind the saved -$242.88 native trade.
    path = [(20002, 20003, 20001, 20002), (20002, 20003, 20000, 20002)]
    assert not run(IOC, path).trades and run(RESTING, path).trades


def test_resting_limit_expires_after_one_entry_bar():
    # 5-minute bar: eligible 10:00 to 10:04 inclusive. The 10:05 minute trades through but is too late.
    above = (20002, 20003, 20001, 20002)
    engine = run(RESTING, [above] * 5 + [(20002, 20003, 19999, 20002)])
    assert not engine.trades and engine.decisions[0]["disposition"] == "LIMIT_EXPIRED"
    assert any(e["type"] == "ORDER_EXPIRED" and e["at"] == stamp(DAY, TEN_AM + 5) for e in engine.events)
    # The last eligible minute still fills.
    assert run(RESTING, [above] * 4 + [(20002, 20003, 20000, 20002)]).trades[0]["entry_time"] == stamp(DAY, TEN_AM + 4)


def test_new_signal_at_expiry_replaces_the_old_order_cleanly():
    above = (20002, 20003, 20001, 20002)
    rows = session([above] * 5 + [(20002, 20003, 20000, 20002)], 20002.0)
    script = {(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000), (DAY, TEN_AM + 5): (1, 19990.0, 20000.25, 5000)}
    engine = RESTING(synthetic_data({DAY: rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted(script), retain_events=True).run()
    assert [d["disposition"] for d in engine.decisions] == ["LIMIT_EXPIRED", "FILLED"]


def test_target_inside_the_fill_minute_is_not_counted_unless_the_close_proves_it():
    # High 20030 beyond the target, low 20000 fills the limit, close 20005. The high may have come first. Stays open and flagged.
    t = run(RESTING, [(20002, 20030, 20000, 20005)]).trades[0]
    assert t["exit_reason"] == "FORCED_FLAT_1545" and t["entry_time"] == stamp(DAY, TEN_AM) and "TARGET_IN_FILL_MINUTE_NOT_COUNTED" in codes(t)
    assert t["target"] == 20020.75
    # Close 20025 is past the target. Close is last, and the fill came before it, so the target fill is certain.
    proven = run(RESTING, [(20002, 20030, 20000, 20025)]).trades[0]
    assert (proven["exit"], proven["exit_reason"], proven["exit_time"]) == (20020.75, "TARGET_2R", stamp(DAY, TEN_AM))


def test_stop_inside_the_fill_minute_is_assumed_after_the_fill():
    # Fill 20000.25, stop fills 19989.75. Loss 10.50 x $2 x 10 = $210, plus $12.20 = $222.20.
    t = run(RESTING, [(20002, 20003, 19985, 19995)]).trades[0]
    assert (t["exit"], t["exit_reason"]) == (19989.75, "STOP") and t["net_pnl"] == pytest.approx(-222.2) and "EXIT_IN_FILL_MINUTE" in codes(t)


def test_same_minute_stop_and_target_assume_the_stop_and_flag_it():
    # Both engines. Stop fill 19989.75. Loss 10.50 x $2 x 10 + $12.20 = $222.20.
    for engine in (IOC, RESTING):
        t = run(engine, [(20000, 20000, 20000, 20000), (20005, 20025, 19985, 20005)]).trades[0]
        assert (t["exit"], t["exit_reason"], t["ambiguous_stop_target"]) == (19989.75, "STOP", 1) and t["net_pnl"] == pytest.approx(-222.2)
        assert "AMBIGUOUS_STOP_TARGET_SAME_MINUTE" in codes(t)


def test_known_ioc_defect_open_beyond_target_is_treated_as_a_stop():
    # D1. The minute opens at 20025, already through the 20020.75 target, then later falls through the stop.
    # The open is first, so a resting target fills before the fall. IOC ignores this. It books a stop, which is
    # conservative but wrong about what the bar shows. Kept unchanged because IOC is frozen by version.
    path = [(20000, 20000, 20000, 20000), (20025, 20026, 19985, 20005)]
    ioc = run(IOC, path).trades[0]
    assert (ioc["exit_reason"], ioc["exit"]) == ("STOP", 19989.75) and "AMBIGUOUS_STOP_TARGET_SAME_MINUTE" in codes(ioc)
    rest = run(RESTING, path).trades[0]
    assert (rest["exit_reason"], rest["exit"]) == ("TARGET_2R", 20020.75) and not codes(rest)
    assert ref.bracket_outcomes(ref.Bar(80100, 80104, 79940, 80020), 1, 79960, 80083) == {ref.TARGET}


def test_gap_through_stop_exits_at_the_open_and_can_exceed_the_planned_risk():
    # Open 19970. Exit 19969.75. Loss 30.50 x $2 x 10 = $610 + $12.20 = $622.20, against $232.20 planned.
    # The $250 cap limits planned risk, not realised loss. Past the -$500 daily floor, so it is labelled a liquidation.
    t = run(IOC, [(20000, 20000, 20000, 20000), (19970, 19970, 19970, 19970)]).trades[0]
    assert t["exit"] == 19969.75 and t["exit_reason"] == "DAILY_GAP_LIQUIDATION" and t["net_pnl"] == pytest.approx(-622.2) and t["initial_risk_usd"] < 250


def test_forced_flat_uses_the_1545_open_less_slippage_before_that_minute_range():
    rows = session([(20000, 20000, 20000, 20000)], 20000.0)
    rows[945 - R.OPENING_MINUTE] = (20005, 20100, 19000, 20005, 5000)
    for engine in (IOC, RESTING):
        e = engine(synthetic_data({DAY: rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted({(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000)})).run()
        t = e.trades[0]
        assert (t["exit"], t["exit_reason"], t["exit_time"]) == (20004.75, "FORCED_FLAT_1545", stamp(DAY, 945))


@pytest.mark.parametrize("engine,expected", [(IOC, "ENTRY_BAR_MISSING"), (RESTING, "LIMIT_EXPIRED")])
def test_orders_never_cross_the_session_boundary(engine, expected):
    flat = [(20000.0, 20000.0, 20000.0, 20000.0, 5000)] * 390
    data = synthetic_data({DAY: flat, NEXT_DAY: flat})
    info = {"evaluation_sessions": [DAY, NEXT_DAY], "roll_sessions": []}
    e = engine(data, CONFIG, info, strategy_cls=scripted({(DAY, 960): (1, 19990.0, 20000.25, 5000)}), retain_events=True).run()
    assert e.decisions[0]["disposition"] == expected and not e.trades and e.position is None


def test_resting_order_cannot_fill_at_or_after_the_forced_flat_minute():
    rows = session([], 20002.0)
    rows[945 - R.OPENING_MINUTE] = (20002, 20003, 19999, 20002, 5000)
    e = RESTING(synthetic_data({DAY: rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted({(DAY, 945): (1, 19990.0, 20000.25, 5000)}), retain_events=True).run()
    assert not e.trades and e.decisions[0]["disposition"] == "LIMIT_EXPIRED"


@pytest.mark.parametrize("engine", [IOC, RESTING])
def test_mes_multiplier(engine, monkeypatch):
    # $5 a point, 0.25 tick. Per contract (10.25 + 0.75) x $5 + $1.22 = $56.22. $250 / $56.22 = 4.44, so 4.
    # Gross 20.50 x $5 x 4 = $410. Fees $4.88. Net $405.12.
    monkeypatch.setitem(execution.PRODUCTS, "MES", {"tick": .25, "point": 5., "fee": 1.22, "max_qty": 10})
    t = run(engine, [(20000, 20000, 20000, 20000), (20010, 20021, 20010, 20020)], product="MES").trades[0]
    assert t["quantity"] == 4 and t["gross_pnl"] == 410.0 and t["net_pnl"] == pytest.approx(405.12)


@pytest.mark.parametrize("engine", [IOC, RESTING])
def test_ten_cent_tick_contract_stays_on_its_grid(engine, monkeypatch):
    # M2K shape: 0.10 tick, $5 a point. Limit 2000.10, stop 1995.00. Open 2000.00, 1 tick: 2000.10. Risk 5.10.
    # Target 2000.10 + 10.20 = 2010.30. Per contract (5.10 + 0.30) x $5 + $1.22 = $28.22. $250 / $28.22 = 8.86, so 8.
    # Gross 10.20 x $5 x 8 = $408. Fees $9.76. Net $398.24.
    monkeypatch.setitem(execution.PRODUCTS, "M2K", {"tick": .1, "point": 5., "fee": 1.22, "max_qty": 10})
    t = run(engine, [(2000.0, 2000.0, 2000.0, 2000.0), (2005.0, 2010.4, 2005.0, 2010.0)], signal=(1, 1995.0, 2000.1, 5000), flat=2000.0, product="M2K").trades[0]
    assert t["entry"] == pytest.approx(2000.1) and t["target"] == pytest.approx(2010.3) and t["quantity"] == 8
    assert t["exit_reason"] == "TARGET_2R" and t["net_pnl"] == pytest.approx(398.24)


def test_short_side_mirrors_long_on_both_engines():
    # Short limit 19999.75, stop 20010. Open 20000, 1 tick worse: 19999.75. Risk 10.25. Target 19979.25, through at 19979.
    for engine in (IOC, RESTING):
        t = run(engine, [(20000, 20000, 20000, 20000), (19990, 19990, 19979, 19985)], signal=(-1, 20010.0, 19999.75, 5000)).trades[0]
        assert (t["entry"], t["target"], t["exit"]) == (19999.75, 19979.25, 19979.25) and t["net_pnl"] == pytest.approx(397.8)


def test_short_resting_limit_needs_a_trade_above_it():
    path = [(19998, 19999.75, 19997, 19998), (19998, 20000, 19997, 19998)]
    t = run(RESTING, path, signal=(-1, 20010.0, 19999.75, 5000)).trades[0]
    assert t["entry"] == 19999.75 and t["entry_time"] == stamp(DAY, TEN_AM + 1)


def test_limits_of_this_model_are_stated_not_hidden():
    # Partial fills are unsupported. One lot traded in the entry minute still fills 10.
    data_rows = session([(20000, 20000, 20000, 20000)], 20000.0)
    data_rows[TEN_AM - R.OPENING_MINUTE] = (20000, 20000, 20000, 20000, 1)
    for engine in (IOC, RESTING):
        e = engine(synthetic_data({DAY: data_rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted({(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000)})).run()
        assert e.trades[0]["quantity"] == 10


def test_minute_bars_cannot_tell_two_real_paths_apart():
    # Two tick paths with the same OHLC, in ticks from 80000: one reaches the target first, one the stop.
    target_first = [80000, 80090, 79950, 80010]
    stop_first = [80000, 79950, 80090, 80010]
    bar = ref.Bar(open=80000, high=80090, low=79950, close=80010)
    target, stop = 80083, 79960
    def replay(points):
        path = [points[0]]
        for point in points[1:]:
            step = 1 if point >= path[-1] else -1
            path += list(range(path[-1] + step, point + step, step))
        return ref.bracket_on_path(path, 1, stop, target)
    assert replay(target_first) == ref.TARGET and replay(stop_first) == ref.STOP
    assert ref.bracket_outcomes(bar, 1, stop, target) == {ref.TARGET, ref.STOP}
    assert ref.worst(ref.bracket_outcomes(bar, 1, stop, target)) == ref.STOP


# Differential: random synthetic minutes, the reference against the engines, tick by tick.

LABEL = {"STOP": ref.STOP, "GAP_STOP": ref.STOP, "DAILY_GAP_LIQUIDATION": ref.STOP, "ACCOUNT_GAP_LIQUIDATION": ref.STOP, "TARGET_2R": ref.TARGET}
BASE_TICKS = 80000


def random_bar(rng, around, spread=100):
    """An arbitrary valid OHLC near `around`, in ticks. Wide enough to reach stops and targets often."""
    points = [around + rng.randint(-spread, spread) for _ in range(4)]
    o, c = points[0], points[1]
    return ref.Bar(o, max(points), min(points), c)


def to_row(bar, tick=.25, volume=5000):
    return (bar.open * tick, bar.high * tick, bar.low * tick, bar.close * tick, volume)


def one_scenario(engine_cls, rng, slip, direction):
    """Signal, then an entry minute and a following minute. Returns the facts to compare."""
    limit = BASE_TICKS + direction
    stop = limit - direction * rng.randint(20, 60)
    # Mostly quiet entry minutes, so many positions survive to be tested in the next minute.
    entry_bar = random_bar(rng, BASE_TICKS + rng.randint(-30, 30), rng.choice([4, 12, 100]))
    later_bar = random_bar(rng, BASE_TICKS + rng.randint(-120, 120), rng.choice([20, 60, 150]))
    settle = BASE_TICKS * .25
    rows = [(settle, settle, settle, settle, 5000)] * 30 + [to_row(entry_bar), to_row(later_bar)]
    data = synthetic_data({DAY: rows})
    script = {(DAY, 600): (direction, stop * .25, limit * .25, 5000)}
    e = engine_cls(data, CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, slip=slip, strategy_cls=scripted(script), retain_events=True)
    e.step(31)
    first_trades = len(e.trades)
    first_position = e.position
    first_decision = dict(e.decisions[0]) if e.decisions else None
    e.step(1)
    return e, entry_bar, later_bar, limit, stop, first_trades, first_position, first_decision


def check_exit(trade, want_outcome, want_exit, slip, where):
    assert LABEL[trade["exit_reason"]] == want_outcome, where
    assert trade["exit"] == pytest.approx(want_exit * .25), where


def compare_after_entry(e, later, direction, entry, stop, target, slip, where, known):
    """The minute after a fill, for a position open at its start."""
    outcomes = ref.bracket_outcomes(later, direction, stop, target)
    want = ref.worst(outcomes)
    if len(e.trades) == 0:
        got = ref.CONTINUE
    else:
        got = LABEL[e.trades[0]["exit_reason"]]
    if got != want:
        known.append((later, entry, stop, target, got, want))
        return
    if want == ref.STOP:
        assert e.trades[0]["exit"] == pytest.approx(ref.stop_exit(later, direction, stop, slip) * .25), where
    if want == ref.TARGET:
        assert e.trades[0]["exit"] == pytest.approx(target * .25), where
    if len(outcomes) > 1:
        assert e.trades[0]["ambiguous_stop_target"] == 1, where


@pytest.mark.parametrize("slip", [1, 3])
@pytest.mark.parametrize("direction", [1, -1])
def test_ioc_agrees_with_the_reference_except_the_documented_defect(slip, direction):
    rng = random.Random(20261102 + slip * 10 + direction)
    compared, disagreements, cancelled = 0, [], 0
    for trial in range(1500):
        e, entry_bar, later, limit, stop, first_trades, first_position, _ = one_scenario(IOC, rng, slip, direction)
        where = f"trial {trial}"
        price, reason = ref.ioc_entry(entry_bar.open, direction, stop, limit, slip)
        if price is None:
            cancelled += 1
            assert e.decisions[0]["disposition"] == reason, where
            assert not e.trades, where
            continue
        target = ref.target_from_fill(price, direction, stop, 2)
        quantity = ref.plan_quantity(ref.MNQ, direction, limit, stop, 0, 0, -200000, 5000)[0]
        if quantity < 1:
            continue
        outcomes = ref.bracket_outcomes(entry_bar, direction, stop, target)
        want = ref.worst(outcomes)
        got = LABEL[e.trades[0]["exit_reason"]] if first_trades else ref.CONTINUE
        assert got == want, where
        assert e.trades[0]["entry"] == pytest.approx(price * .25) if first_trades else first_position.entry == pytest.approx(price * .25), where
        if first_trades:
            continue
        compare_after_entry(e, later, direction, price, stop, target, slip, where, disagreements)
        compared += 1
    assert cancelled and compared > 200
    assert disagreements, "The documented defect should appear in this sample"
    for later, entry, stop, target, got, want in disagreements:
        # Only one class: the minute opens through the target and later reaches the stop.
        assert got == ref.STOP and want == ref.TARGET and direction * (later.open - target) >= 1


@pytest.mark.parametrize("slip", [1, 3])
@pytest.mark.parametrize("direction", [1, -1])
def test_resting_agrees_with_the_reference_with_no_exceptions(slip, direction):
    rng = random.Random(20261103 + slip * 10 + direction)
    no_fill = at_open = through = 0
    for trial in range(1500):
        e, entry_bar, later, limit, stop, first_trades, first_position, first_decision = one_scenario(RESTING, rng, slip, direction)
        where = f"trial {trial}"
        if ref.plan_quantity(ref.MNQ, direction, limit, stop, 0, 0, -200000, 5000)[0] < 1:
            continue
        price, kind = ref.resting_entry(entry_bar, direction, limit, slip)
        if price is None:
            no_fill += 1
            continue
        target = ref.target_from_fill(max(price, stop + 1) if direction == 1 else min(price, stop - 1), direction, stop, 2)
        if direction * (price - stop) <= 0:
            # Fill at or through the stop: out in the same minute at the open less the ticks.
            t = e.trades[0]
            assert t["entry"] == pytest.approx(price * .25) and t["exit_reason"] in ("GAP_STOP", "DAILY_GAP_LIQUIDATION"), where
            assert t["exit"] == pytest.approx(ref.stop_exit(entry_bar, direction, stop, slip) * .25), where
            continue
        if kind == "AT_OPEN":
            at_open += 1
            outcomes = ref.bracket_outcomes(entry_bar, direction, stop, target)
        else:
            through += 1
            outcomes = ref.resting_fill_minute_outcomes(entry_bar, direction, limit, stop, target)
        want = ref.worst(outcomes)
        got = LABEL[e.trades[0]["exit_reason"]] if first_trades else ref.CONTINUE
        assert got == want, f"{where} {kind} {entry_bar} limit {limit} stop {stop} target {target}: {got} vs {outcomes}"
        if first_trades:
            t = e.trades[0]
            assert t["entry"] == pytest.approx(price * .25), where
            if want == ref.STOP and kind == "THROUGH":
                assert t["exit"] == pytest.approx((stop - direction * slip) * .25), where
            elif want == ref.STOP:
                assert t["exit"] == pytest.approx(ref.stop_exit(entry_bar, direction, stop, slip) * .25), where
            if want == ref.TARGET:
                assert t["exit"] == pytest.approx(target * .25), where
            continue
        assert first_position.entry == pytest.approx(price * .25), where
        outcomes = ref.bracket_outcomes(later, direction, stop, target)
        want = ref.worst(outcomes)
        got = LABEL[e.trades[0]["exit_reason"]] if e.trades else ref.CONTINUE
        assert got == want, f"{where} later {later} stop {stop} target {target}: {got} vs {outcomes}"
    assert no_fill and at_open and through


def test_sizing_agrees_with_exact_arithmetic():
    rng = random.Random(202611)
    settle = 20000.0
    data = synthetic_data({DAY: [(settle, settle, settle, settle, 5000)] * 31})
    mismatches = 0
    for _ in range(4000):
        closed = rng.randint(-150000, 300000)          # Cents
        day_net = rng.randint(-60000, 40000)
        floor = rng.choice([-200000, -150000, -100000, 0])
        if closed - floor <= 0 or day_net <= -50000:
            continue
        direction = rng.choice([1, -1])
        limit = 80000 + direction
        stop = limit - direction * rng.randint(1, 400)
        volume = rng.choice([50, 100, 150, 500, 1000, 5000])
        e = IOC(data, CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []})
        e.step(30)
        e.pnl, e.day_start_pnl = closed / 100, (closed - day_net) / 100
        e.account.floor = floor / 100
        signal = {"config": "S", "session": DAY, "contract": "SYNTH", "signal_time": e.clock_iso, "direction": direction, "signal_close": settle, "stop": stop * .25, "limit": limit * .25,
                  "prior5_volume": float(volume), "htf_aligned": True, "signal_eligible": True, "reason": "ELIGIBLE", "setup": "S", "volatility_regime": "UNCLASSIFIED", "atr": 0.}
        e._decide(signal, data.bar(29))
        decision = e.decisions[0]
        quantity, reason, _ = ref.plan_quantity(ref.MNQ, direction, limit, stop, closed, day_net, floor, volume)
        if decision["planned_quantity"] != quantity or (decision["disposition"] if decision["disposition"] != "ORDER_SUBMITTED" else None) != reason:
            mismatches += 1
    assert mismatches == 0


def test_market_entry_sensitivity_ignores_the_limit_and_books_a_gap_as_a_loss():
    # Open 20010, well past the 20000.25 limit. 1 tick: 20010.25. Risk 20.25, target 20050.75. Sized on the plan, 10.
    # Stop fill 19989.75 is 20.50 points from entry: $410 + $12.20 = $422.20, against a $232.20 reserve at the limit.
    path = [(20010, 20010, 20010, 20010), (20000, 20000, 19985, 19990)]
    assert not run(IOC, path).trades
    assert run(RESTING, path).trades[0]["entry"] == 20000.25, "The resting limit waits for the pullback, and fills at its limit"
    engine = run(RL.MarketEntryEngine, path)
    t = engine.trades[0]
    assert t["entry"] == ref.market_entry(80040, 1, 1) * .25 == 20010.25 and t["target"] == 20050.75
    assert t["exit"] == 19989.75 and t["net_pnl"] == pytest.approx(-422.2) and t["net_pnl"] < -engine.decisions[0]["worst_planned_risk"]


@pytest.mark.parametrize("engine,fills", [(RL.FillOnTouchEngine, True), (RESTING, False), (RL.TwoTicksThroughEngine, False)])
def test_fill_probability_variants_on_an_exact_touch(engine, fills):
    assert bool(run(engine, [(20002, 20003, 20000.25, 20002)]).trades) is fills


@pytest.mark.parametrize("engine,fills", [(RL.FillOnTouchEngine, True), (RESTING, True), (RL.TwoTicksThroughEngine, False)])
def test_fill_probability_variants_one_tick_through(engine, fills):
    assert bool(run(engine, [(20002, 20003, 20000, 20002)]).trades) is fills


def test_two_ticks_through_fills_all_variants():
    for engine in (RL.FillOnTouchEngine, RESTING, RL.TwoTicksThroughEngine):
        assert run(engine, [(20002, 20003, 19999.75, 20002)]).trades[0]["entry"] == 20000.25


def test_trade_records_slippage_by_source():
    # Marketable open: 20000 to 20000.25 is 0.25 x $2 x 10 = $5. Stop exit at 1 tick: another $5. A limit-through fill pays no entry slippage.
    stop = [(20000, 20000, 20000, 20000), (19995, 19995, 19985, 19988)]
    t = run(RESTING, stop).trades[0]
    assert (t["fill_kind"], t["entry_slippage_usd"], t["exit_slippage_usd"]) == ("AT_OPEN", 5.0, 5.0)
    target = run(RESTING, [(20002, 20003, 20000, 20002), (20010, 20021, 20010, 20020)]).trades[0]
    assert (target["fill_kind"], target["entry_slippage_usd"], target["exit_slippage_usd"]) == ("THROUGH", 0.0, 0.0)


def test_v2_refuses_reentry_on_the_exit_bar_and_v1_does_not():
    # A stop at 10:01 is inside the 10:00 to 10:05 bar. A signal at that bar's 10:05 close is the same bar as the exit.
    # The specification forbids it. v1 and IOC allow it, v2 refuses it, and a signal at 10:10 is allowed everywhere.
    script = {(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000), (DAY, TEN_AM + 5): (1, 19990.0, 20000.25, 5000), (DAY, TEN_AM + 10): (1, 19990.0, 20000.25, 5000)}
    rows = session([(20000, 20000, 20000, 20000), (19995, 19995, 19985, 19995), (20000, 20000, 20000, 20000)], 20000.0)
    info = {"evaluation_sessions": [DAY], "roll_sessions": []}
    run_with = lambda cls: cls(synthetic_data({DAY: rows}), CONFIG, info, strategy_cls=scripted(script), retain_events=True).run()
    assert [d["disposition"] for d in run_with(RESTING).decisions][:2] == ["FILLED", "FILLED"]
    assert [d["disposition"] for d in run_with(IOC).decisions][:2] == ["FILLED", "FILLED"]
    v2 = run_with(RL.RestingLimitV2Engine)
    assert [d["disposition"] for d in v2.decisions] == ["FILLED", "SAME_BAR_REENTRY_BLOCKED", "FILLED"]
    assert any(e["type"] == "DECISION" and e["disposition"] == "SAME_BAR_REENTRY_BLOCKED" for e in v2.events)
    assert v2.trades[1]["signal_time"] == stamp(DAY, TEN_AM + 10) and v2.model == "replay_resting_limit_v2"


def test_v2_still_blocks_while_a_position_is_open():
    script = {(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000), (DAY, TEN_AM + 5): (1, 19990.0, 20000.25, 5000)}
    rows = session([(20000, 20000, 20000, 20000)], 20000.0)
    v2 = RL.RestingLimitV2Engine(synthetic_data({DAY: rows}), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, strategy_cls=scripted(script)).run()
    assert [d["disposition"] for d in v2.decisions] == ["FILLED", "POSITION_OPEN"]


def test_cost_and_eligibility_are_reported_apart():
    from src.backtest import execution_reports as X
    # Same fills, 2 more ticks a side: 10 contracts x 2 x 0.50 x 2 = $20 less.
    path = [(20000, 20000, 20000, 20000), (19995, 19995, 19985, 19988)]
    engine = run(RESTING, path)
    base_net = engine.trades[0]["net_pnl"]
    cost = X.same_fill_cost(engine.trades, 2, .25, 2.)
    assert cost["fills"] == 1 and cost["net_usd"] == pytest.approx(base_net - 20.0)
    # At 3 ticks IOC drops the trade outright. That is eligibility, and the row says so instead of showing a cost result.
    ioc3 = run(IOC, path, slip=3)
    row = X.eligibility_row("IOC 3 ticks", ioc3.trades, ioc3.decisions)
    assert row["fills"] == 0 and row["signals"] == 1 and row["outcomes"] == {"IOC_PRICE_LIMIT_NOT_FILLED": 1}


def test_gap_risk_reports_realised_loss_over_plan():
    from src.backtest import execution_reports as X
    # Open 19970 against a stop at 19990. Loss $622.20. Plan at the actual 1 tick: 10.50 x $2 x 10 + $12.20 = $222.20. So $400.00 over.
    engine = run(RESTING, [(20000, 20000, 20000, 20000), (19970, 19970, 19970, 19970)])
    report = X.gap_risk(engine.trades)
    assert report["trades_over_plan"] == 1 and report["gap_exits"] == 1
    assert report["largest_realised_loss_usd"] == pytest.approx(622.2) and report["total_over_plan_usd"] == pytest.approx(400.0)


def test_trade_statistics_by_hand():
    from src.backtest import execution_reports as X
    trades = [{"session": "a", "net_pnl": 100.0, "gross_pnl": 101.0, "fees": 1.0, "direction": 1, "net_r": 1.0, "initial_risk_usd": 100.0, "exit_reason": "TARGET_2R", "entry_time": "2025-04-14T10:00:00-04:00", "exit_time": "2025-04-14T10:30:00-04:00"},
              {"session": "b", "net_pnl": -50.0, "gross_pnl": -49.0, "fees": 1.0, "direction": -1, "net_r": -.5, "initial_risk_usd": 100.0, "exit_reason": "STOP", "entry_time": "2025-04-15T10:00:00-04:00", "exit_time": "2025-04-15T10:10:00-04:00"},
              {"session": "c", "net_pnl": -25.0, "gross_pnl": -24.0, "fees": 1.0, "direction": 1, "net_r": -.25, "initial_risk_usd": 100.0, "exit_reason": "STOP", "entry_time": "2025-04-16T10:00:00-04:00", "exit_time": "2025-04-16T10:20:00-04:00"}]
    sessions = [{"net_pnl": 100.0}, {"net_pnl": -50.0}, {"net_pnl": -25.0}, {"net_pnl": 0.0}]
    s = X.trade_statistics(trades, sessions)
    assert s["net_usd"] == 25.0 and s["gross_usd"] == 28.0 and s["commission_usd"] == 3.0 and s["win_rate"] == pytest.approx(1 / 3)
    assert s["average_win_usd"] == 100.0 and s["average_loss_usd"] == -37.5 and s["profit_factor"] == pytest.approx(100 / 75)
    assert s["expectancy_usd"] == pytest.approx(25 / 3) and s["expectancy_r"] == pytest.approx(.25 / 3)
    assert s["max_drawdown_closed_usd"] == 75.0 and s["mean_minutes_in_trade"] == 20.0 and s["net_without_best_trade_usd"] == -75.0
    assert s["long"] == {"trades": 2, "net_usd": 75.0} and s["short"] == {"trades": 1, "net_usd": -50.0}


def test_resting_variant_is_a_separate_version_and_does_not_disturb_ioc():
    path = [(20000, 20000, 20000, 20000), (20010, 20021, 20010, 20020)]
    ioc, resting = run(IOC, path), run(RESTING, path)
    assert ioc.chain != resting.chain
    assert ioc.trades[0]["net_pnl"] == resting.trades[0]["net_pnl"]
    order = next(e for e in resting.events if e["type"] == "ORDER_SUBMITTED")
    assert order["order_type"] == "RESTING_LIMIT_ONE_ENTRY_BAR" and RL.EXECUTION_MODEL == "replay_resting_limit_v1"
    assert next(e for e in ioc.events if e["type"] == "ORDER_SUBMITTED")["order_type"] == "IOC_NEXT_MINUTE_OPEN"
    assert run(RESTING, path).chain == resting.chain


def test_ioc_engine_file_is_the_verified_one():
    import hashlib
    digest = hashlib.sha256(Path(R.__file__).read_bytes()).hexdigest()
    assert digest.startswith("7dee9f55157b"), "IOC engine changed since its 24-run verification"


def test_no_route_runs_the_resting_variant_on_market_data():
    root = Path(__file__).parents[1]
    for module in ("src/backtest/replay_service.py", "src/app/replay_routes.py", "scripts/verify_replay.py"):
        assert "replay_resting_limit" not in (root / module).read_text()


def test_reference_shares_no_code_with_the_engines():
    source = (Path(__file__).parent / "reference" / "fill_reference.py").read_text()
    assert "from src" not in source and "import src" not in source and "research_execution" not in source.replace("# ", "").split('"""', 2)[2]


def test_reachable_target_gate_uses_only_prior_sessions_and_refuses_before_sizing():
    sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
    import pandas as pd
    import run_reachable_target_gate as gate
    # 25 sessions with a range of 10.00, then a session with a range of 100.00. Its own range cannot affect its figure.
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-06", periods=26)]
    frame = pd.DataFrame({"session_end_date": days, "high": [110.] * 25 + [200.], "low": [100.] * 26})
    ranges = gate.average_ranges(frame)
    assert days[19] not in ranges and ranges[days[20]] == 10.0 and ranges[days[25]] == 10.0
    # Half of a 40-point average range is 20. A stop 10.25 points from the limit passes. A stop 25.25 away is refused, with no order.
    rows = session([(20000, 20000, 20000, 20000)], 20000.0)
    info = {"evaluation_sessions": [DAY], "roll_sessions": []}
    gated = gate.gated(RL.RestingLimitV2Engine, {DAY: 40.0}, "test-gate")
    passed = gated(synthetic_data({DAY: rows}), CONFIG, info, strategy_cls=scripted({(DAY, TEN_AM): (1, 19990.0, 20000.25, 5000)})).run()
    assert passed.decisions[0]["disposition"] == "FILLED"
    refused = gated(synthetic_data({DAY: rows}), CONFIG, info, strategy_cls=scripted({(DAY, TEN_AM): (1, 19975.0, 20000.25, 5000)}), retain_events=True).run()
    assert refused.decisions[0]["disposition"] == gate.REFUSAL and not refused.trades
    assert not any(e["type"] == "ORDER_SUBMITTED" for e in refused.events)


def test_equity_sizing_caps_notional_and_keeps_limits_on_the_penny():
    sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
    import run_cross_market_pilot as pilot
    # $600 stock, $250 budget, stop 0.50 away. Per share 0.50 + 0.03 reserve + 0.01 fee = 0.54, so 462 by risk.
    # Notional cap: $100,000 / 600.01 = 166 shares. The cap binds. A sub-penny limit of 600.005 moves up against a long.
    execution.PRODUCTS["SYNTHEQ"] = pilot.EQUITY_PRODUCT
    rows = session([(600.0, 600.0, 600.0, 600.0)], 600.0, volume=100000)
    info = {"evaluation_sessions": [DAY], "roll_sessions": []}
    e = pilot.equity(RL.RestingLimitV2Engine)(synthetic_data({DAY: rows}), CONFIG, info, product="SYNTHEQ", strategy_cls=scripted({(DAY, TEN_AM): (1, 599.51, 600.005, 100000)})).run()
    t = e.trades[0]
    assert t["quantity"] == 166 and t["entry"] == 600.01 and t["fees"] == pytest.approx(1.66)
    del execution.PRODUCTS["SYNTHEQ"]
