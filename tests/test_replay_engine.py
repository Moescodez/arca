"""Replay engine: hand-calculated fills, causal order, and tests that catch deliberate errors."""
import pandas as pd
import pytest

from src.backtest import replay_engine as R


CONFIG = {"id": "SYNTH-2R", "family": "TREND_PULLBACK", "tf": 5, "exit": "2R", "reward_risk": 2, "htf": True}
MID = 20000.0


def sessions_frame(days=("2025-04-14",), price=MID, volume=5000, edits=None, drop=()):
    """Flat 390-minute sessions. edits maps (day, 'HH:MM') to any of open, high, low, close."""
    rows = []
    for day in days:
        for minute in range(390):
            et = pd.Timestamp(day + " 09:30", tz="America/New_York") + pd.Timedelta(minutes=minute)
            key = (day, et.strftime("%H:%M"))
            if key in drop:
                continue
            row = {"open": price, "high": price, "low": price, "close": price, "volume": volume, "session_end_date": day,
                   "selected_contract": "MNQM5", "roll_event": False, "bar_start_utc": et.tz_convert("UTC"), "bar_start_et": et, "instrument": "MNQ"}
            row.update((edits or {}).get(key, {}))
            rows.append(row)
    return pd.DataFrame(rows)


def scripted(script):
    """Rules replaced by a fixed list of signals, so only execution is under test.

    script maps (day, signal bar end 'HH:MM') to (direction, stop, limit, volume).
    """
    class Scripted(R.RegisteredRules):
        def on_minute(self, m, emit):
            end = (pd.Timestamp(m.iso_et) + pd.Timedelta(minutes=1)).strftime("%H:%M")
            item = script.get((m.session, end))
            if item is None:
                return None
            d, stop, limit, volume = item
            return {"config": self.config["id"], "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et, "direction": d,
                    "signal_close": m.close, "stop": stop, "limit": limit, "prior5_volume": float(volume), "htf_aligned": True, "signal_eligible": True,
                    "reason": "ELIGIBLE", "setup": "SCRIPTED", "volatility_regime": "UNCLASSIFIED", "atr": 0.}
    return Scripted


def run(frame, script, days=("2025-04-14",), slip=1, roll=(), retain=True):
    info = {"evaluation_sessions": list(days), "roll_sessions": list(roll)}
    engine = R.ReplayEngine(R.MinuteData(frame), CONFIG, info, slip=slip, strategy_cls=scripted(script), retain_events=retain)
    return engine.run()


LONG = {("2025-04-14", "10:00"): (1, 19990.0, 20000.25, 5000)}
DAY = "2025-04-14"


def test_long_fills_next_minute_open_and_target_needs_a_tick_through():
    # Entry 20000 + 1 tick. Risk 10.25. Target 20000.25 + 20.5 = 20020.75.
    # Size: per contract (10.25 + 0.75) x $2 + $1.22 = $23.22, so $250 buys 10.
    frame = sessions_frame(edits={(DAY, "10:30"): {"high": 20021.0}})
    trade = run(frame, LONG).trades[0]
    assert trade["entry"] == 20000.25 and trade["entry_time"].startswith(DAY + "T10:00")
    assert trade["target"] == 20020.75 and trade["quantity"] == 10
    assert trade["exit"] == 20020.75 and trade["exit_reason"] == "TARGET_2R" and trade["exit_time"].startswith(DAY + "T10:30")
    assert trade["gross_pnl"] == pytest.approx(410.0) and trade["fees"] == pytest.approx(12.2) and trade["net_pnl"] == pytest.approx(397.8)


def test_target_touch_without_trade_through_does_not_fill_and_is_flagged():
    frame = sessions_frame(edits={(DAY, "10:30"): {"high": 20020.75}})
    trade = run(frame, LONG).trades[0]
    assert trade["exit_reason"] == "FORCED_FLAT_1545"
    assert [u["code"] for u in trade["uncertainty"]] == ["TARGET_TOUCHED_NOT_TRADED_THROUGH"]


def test_stop_and_target_in_one_minute_assume_stop_first_and_report_uncertainty():
    frame = sessions_frame(edits={(DAY, "10:30"): {"high": 20025.0, "low": 19985.0}})
    engine = run(frame, LONG)
    trade = engine.trades[0]
    assert trade["exit"] == 19989.75 and trade["exit_reason"] == "STOP" and trade["ambiguous_stop_target"] == 1
    assert "AMBIGUOUS_STOP_TARGET_SAME_MINUTE" in [u["code"] for u in trade["uncertainty"]]
    assert any(e["type"] == "EXECUTION_UNCERTAIN" for e in engine.events)
    assert trade["net_pnl"] == pytest.approx(-(20000.25 - 19989.75) * 2 * 10 - 12.2)


def test_stop_in_the_entry_minute_is_flagged():
    frame = sessions_frame(edits={(DAY, "10:00"): {"low": 19985.0}})
    trade = run(frame, LONG).trades[0]
    assert trade["exit_reason"] == "STOP" and trade["exit_time"] == trade["entry_time"]
    assert "EXIT_IN_ENTRY_MINUTE" in [u["code"] for u in trade["uncertainty"]]


def test_gap_through_the_stop_exits_at_the_open_less_slippage():
    frame = sessions_frame(edits={(DAY, "10:30"): {"open": 19980.0, "high": 19981.0, "low": 19975.0, "close": 19980.0}})
    trade = run(frame, LONG).trades[0]
    assert trade["exit_reason"] == "GAP_STOP" and trade["exit"] == 19979.75


def test_forced_flat_at_1545_open_less_slippage_before_that_minute_range():
    frame = sessions_frame(edits={(DAY, "15:45"): {"open": 20005.0, "high": 20050.0, "low": 19900.0}})
    trade = run(frame, LONG).trades[0]
    assert trade["exit_reason"] == "FORCED_FLAT_1545" and trade["exit"] == 20004.75 and trade["exit_time"].startswith(DAY + "T15:45")


def test_three_tick_costs_move_entry_and_stop_fill():
    script = {(DAY, "10:00"): (1, 19990.0, 20001.0, 5000)}
    frame = sessions_frame(edits={(DAY, "10:30"): {"low": 19985.0}})
    trade = run(frame, script, slip=3).trades[0]
    assert trade["entry"] == 20000.75 and trade["exit"] == 19989.25


def test_short_side_mirrors_long():
    script = {(DAY, "10:00"): (-1, 20010.0, 19999.75, 5000)}
    frame = sessions_frame(edits={(DAY, "10:30"): {"low": 19979.0}})
    trade = run(frame, script).trades[0]
    # Entry 19999.75, risk 10.25, target 19979.25, reached by trading a tick through.
    assert trade["entry"] == 19999.75 and trade["target"] == 19979.25 and trade["exit_reason"] == "TARGET_2R" and trade["net_pnl"] > 0


@pytest.mark.parametrize("edits,expected", [
    ({(DAY, "10:00"): {"open": 20002.0, "high": 20002.0}}, "IOC_PRICE_LIMIT_NOT_FILLED"),
    ({(DAY, "10:00"): {"open": 19985.0, "low": 19985.0}}, "GAP_INVALIDATED_STOP"),
])
def test_orders_cancel_when_the_next_open_breaks_the_rules(edits, expected):
    engine = run(sessions_frame(edits=edits), LONG)
    assert not engine.trades and engine.decisions[0]["disposition"] == expected
    assert any(e["type"] == "ORDER_REJECTED" and e["reason"] == expected for e in engine.events)


def test_risk_and_liquidity_caps_refuse_before_any_order():
    wide = run(sessions_frame(), {(DAY, "10:00"): (1, 19800.0, 20000.25, 5000)})
    assert wide.decisions[0]["disposition"] == "RISK_OR_LIQUIDITY_CAP" and wide.decisions[0]["planned_quantity"] == 0
    thin = run(sessions_frame(), {(DAY, "10:00"): (1, 19990.0, 20000.25, 500)})
    assert thin.decisions[0]["disposition"] == "LIQUIDITY_CAP_REJECTED"
    assert not any(e["type"] == "ORDER_SUBMITTED" for e in wide.events + thin.events)


def test_position_lock_and_daily_trade_cap():
    script = {(DAY, "10:00"): (1, 19990.0, 20000.25, 5000), (DAY, "10:10"): (1, 19990.0, 20000.25, 5000),
              (DAY, "11:00"): (1, 19990.0, 20000.25, 5000), (DAY, "12:00"): (1, 19990.0, 20000.25, 5000)}
    frame = sessions_frame(edits={(DAY, "10:30"): {"high": 20021.0}, (DAY, "11:30"): {"high": 20021.0}})
    dispositions = [d["disposition"] for d in run(frame, script).decisions]
    assert dispositions == ["FILLED", "POSITION_OPEN", "FILLED", "DAILY_TRADE_CAP"]


def test_reentry_waits_for_the_bar_after_the_exit():
    script = {(DAY, "10:00"): (1, 19990.0, 20000.25, 5000), (DAY, "10:30"): (1, 19990.0, 20000.25, 5000), (DAY, "10:35"): (1, 19990.0, 20000.25, 5000)}
    frame = sessions_frame(edits={(DAY, "10:28"): {"high": 20021.0}})
    # Exit in the 10:28 minute. Its 5-minute bar ends 10:30, which is when entries are allowed again.
    dispositions = [d["disposition"] for d in run(frame, script).decisions]
    assert dispositions[1] == "FILLED"


def test_daily_loss_lock_after_a_large_gap_loss():
    # Ten contracts gap 30 points against: about -$617, past the -$500 daily floor, short of the -$2,000 account floor.
    script = {(DAY, "10:00"): (1, 19990.0, 20000.25, 5000), (DAY, "12:00"): (1, 19960.0, 19970.25, 5000)}
    edits = {}
    for minute in range(330):
        stamp = (pd.Timestamp(DAY + " 10:30") + pd.Timedelta(minutes=minute))
        edits[(DAY, stamp.strftime("%H:%M"))] = {"open": 19970.0, "high": 19970.0, "low": 19970.0, "close": 19970.0}
    engine = run(sessions_frame(edits=edits), script)
    assert engine.trades[0]["exit_reason"] == "DAILY_GAP_LIQUIDATION" and engine.account.status != "BREACHED_ACCOUNT"
    assert engine.trades[0]["net_pnl"] < -500
    assert engine.decisions[1]["disposition"] == "DAILY_RISK_LOCK"


def test_roll_session_records_signals_and_refuses_trades():
    engine = run(sessions_frame(), LONG, roll=[DAY])
    assert engine.decisions[0]["disposition"] == "ROLL_SESSION_EXCLUDED" and not engine.trades


def test_missing_minute_is_reported_never_filled_and_blocks_new_entries():
    frame = sessions_frame(drop={(DAY, "09:58")})
    engine = run(frame, LONG)
    gaps = [e for e in engine.events if e["type"] == "DATA_GAP"]
    assert gaps and gaps[0]["missing_minutes"] == 1
    assert engine.decisions[0]["disposition"] == "DATA_GAP_SESSION_BLOCKED" and not engine.trades
    assert engine.cursor == 389
    # The real bar builders drop the incomplete 5- and 15-minute bars rather than filling them.
    bars = R.ReplayEngine(R.MinuteData(frame), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []}, retain_events=True).run().events
    five = [e for e in bars if e["type"] == "BAR_CLOSED" and e["tf"] == 5]
    assert len(five) == 77 and not any(e["start"].startswith(DAY + "T09:55") for e in five)
    assert not [e for e in bars if e["type"] == "BAR_CLOSED" and e["tf"] == 15 and e["start"].startswith(DAY + "T09:45")]


def test_higher_timeframe_bars_publish_only_at_their_close_across_dst():
    # 2025-03-07 is EST and 2025-03-10 is EDT. Both open at 09:30 New York.
    days = ("2025-03-07", "2025-03-10")
    frame = sessions_frame(days=days)
    assert frame.bar_start_utc.iloc[0].hour == 14 and frame.bar_start_utc.iloc[390].hour == 13
    engine = R.ReplayEngine(R.MinuteData(frame), CONFIG, {"evaluation_sessions": [], "roll_sessions": []}, retain_events=True).run()
    hours = [e for e in engine.events if e["type"] == "HTF_UPDATE" and e["tf"] == 60]
    assert [e["source_end"][11:16] for e in hours[:6]] == ["10:30", "11:30", "12:30", "13:30", "14:30", "15:30"]
    assert len(hours) == 12 and all(e["at"] == e["source_end"] for e in hours)
    fifteen = [e for e in engine.events if e["type"] == "HTF_UPDATE" and e["tf"] == 15]
    assert len(fifteen) == 52 and all(e["at"] == e["source_end"] for e in fifteen)


def test_ema_matches_pandas_within_rounding():
    closes = pd.Series([20000 + ((i * 37) % 101) * .25 for i in range(600)], dtype=float)
    for span in (20, 50):
        ema = R.EMA(span)
        ours = [ema.add(x) for x in closes]
        assert max(abs(a - b) for a, b in zip(ours, closes.ewm(span=span, adjust=False).mean())) < 1e-9


@pytest.mark.parametrize("corrupt,expected", [
    (lambda f: f.iloc[list(range(100, 200)) + list(range(100)) + list(range(200, 390))].reset_index(drop=True), "UNORDERED_OR_DUPLICATE_BARS"),
    (lambda f: pd.concat([f.iloc[:100], f.iloc[99:]]).reset_index(drop=True), "UNORDERED_OR_DUPLICATE_BARS"),
    (lambda f: f.assign(bar_start_et=f.bar_start_et + pd.Timedelta(hours=1)), "ET_AND_UTC_DISAGREE"),
    (lambda f: f.assign(bar_start_et=f.bar_start_et + pd.Timedelta(minutes=1), bar_start_utc=f.bar_start_utc + pd.Timedelta(minutes=1)), "BAR_OUTSIDE_REGULAR_SESSION"),
    (lambda f: f.iloc[:-1].assign(bar_start_et=f.bar_start_et + pd.Timedelta(minutes=1), bar_start_utc=f.bar_start_utc + pd.Timedelta(minutes=1)), "SESSION_OPEN_NOT_0930"),
    (lambda f: f.assign(bar_start_et=f.bar_start_et.dt.tz_convert("UTC")), "ET_COLUMN_NOT_NEW_YORK"),
    (lambda f: f.assign(high=f.high - 5), "INVALID_OHLC_GEOMETRY"),
    (lambda f: f.assign(session_end_date="2025-04-15"), "SESSION_DATE_NOT_ET_DATE"),
    (lambda f: f.assign(close=float("nan")), "NONFINITE_VALUE"),
])
def test_bad_timestamps_and_prices_are_refused_rather_than_repaired(corrupt, expected):
    with pytest.raises(R.ReplayDataError, match=expected):
        R.MinuteData(corrupt(sessions_frame()))


def test_the_clock_refuses_to_show_a_bar_it_has_not_reached():
    engine = R.ReplayEngine(R.MinuteData(sessions_frame()), CONFIG, {"evaluation_sessions": [DAY], "roll_sessions": []})
    engine.step(10)
    assert len(engine.visible_minutes(0, 10)) == 10
    with pytest.raises(R.FutureAccessError):
        engine.visible_minutes(0, 11)


class LeakyRules(R.RegisteredRules):
    """A deliberate look-ahead bug: goes long when the next minute will close higher."""
    data = None

    def on_minute(self, m, emit):
        future = self.data.close[m.index + 1]
        if future > m.close:
            return {"config": self.config["id"], "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et, "direction": 1,
                    "signal_close": m.close, "stop": m.close - 10, "limit": m.close + .25, "prior5_volume": 5000.0, "htf_aligned": True, "signal_eligible": True,
                    "reason": "ELIGIBLE", "setup": "LEAK", "volatility_regime": "UNCLASSIFIED", "atr": 0.}
        return None


def _sloping(days=("2025-04-14", "2025-04-15")):
    frame = sessions_frame(days=days)
    wave = [(i * 7) % 23 * .25 for i in range(len(frame))]
    for name in ("open", "close"):
        frame[name] = frame[name] + wave
    frame["high"] = frame[["open", "close"]].max(axis=1) + .5
    frame["low"] = frame[["open", "close"]].min(axis=1) - .5
    return frame


def test_prefix_audit_catches_a_rule_that_reads_a_later_bar():
    frame = _sloping()
    info = {"evaluation_sessions": list(frame.session_end_date.unique()), "roll_sessions": []}
    plant = lambda data: setattr(LeakyRules, "data", data)
    problems = R.prefix_audit(frame, CONFIG, info, [60, 200, 400], strategy_cls=LeakyRules, before_run=plant)
    assert [p["problem"] for p in problems] == ["NEEDED_A_LATER_BAR"] * 3
    # The clean rules on the same data pass the same audit.
    assert R.prefix_audit(frame, CONFIG, info, [60, 200, 400]) == []


def test_changing_only_later_bars_cannot_change_earlier_state():
    frame = _sloping()
    info = {"evaluation_sessions": list(frame.session_end_date.unique()), "roll_sessions": []}
    base = R.ReplayEngine(R.MinuteData(frame), CONFIG, info)
    base.step(450)
    altered = frame.copy()
    for name in ("open", "high", "low", "close"):
        altered.loc[altered.index >= 450, name] += 500
    other = R.ReplayEngine(R.MinuteData(altered), CONFIG, info)
    other.step(450)
    assert base.chain == other.chain
    base.step(1)
    other.step(1)
    assert base.chain != other.chain


class FormingHourRules(R.RegisteredRules):
    """A deliberate error: uses the 60-minute bar that is still forming as the hourly state."""

    def _on_entry_bar(self, r, emit):
        hour = self.builders[60]
        if hour.key is not None and hour.count and hour.count < 60:
            self.hour = {"source_end": r.iso_end, "source_end_utc": hour.start_utc + 3600, "close": r.close, "ema20": r.ema20, "ema50": r.ema50,
                         "ema50_3_bars_ago": None, "trend": 1, "warmup": False}
        return super()._on_entry_bar(r, emit)


class LateStructureRules(R.RegisteredRules):
    """A deliberate error: takes 15-minute structure completed at this bar's close, not its open."""

    def structure_asof(self, start_utc):
        return self.structure[-1] if self.structure else None


@pytest.mark.parametrize("rules,phrase", [(FormingHourRules, "Hourly state"), (LateStructureRules, "Structure from")])
def test_event_audit_catches_higher_timeframe_look_ahead(rules, phrase):
    days = tuple(d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-04-07", periods=3))
    frame = _sloping(days)
    config = {**CONFIG, "tf": 15}
    info = {"evaluation_sessions": list(days), "roll_sessions": []}
    clean = R.ReplayEngine(R.MinuteData(frame), config, info, retain_events=True).run()
    assert any(e["type"] == "RULE_EVAL" for e in clean.events)
    assert R.audit_events(clean.events, 15) == []
    broken = R.ReplayEngine(R.MinuteData(frame), config, info, retain_events=True, strategy_cls=rules).run()
    assert any(phrase in p for p in R.audit_events(broken.events, 15))


def test_event_audit_catches_reordered_events():
    frame = sessions_frame(edits={(DAY, "10:30"): {"high": 20021.0}})
    events = run(frame, LONG).events
    assert R.audit_events(events, 5) == []
    fill = next(i for i, e in enumerate(events) if e["type"] == "ORDER_FILLED")
    order = next(i for i, e in enumerate(events) if e["type"] == "ORDER_SUBMITTED")
    swapped = list(events)
    swapped[fill], swapped[order] = swapped[order], swapped[fill]
    assert R.audit_events(swapped, 5)
    backwards = [dict(e) for e in events]
    backwards[fill]["at"] = DAY + "T09:31:00-04:00"
    assert any("backwards" in p for p in R.audit_events(backwards, 5))


def test_batching_and_retention_cannot_change_the_evidence_chain():
    frame = _sloping()
    info = {"evaluation_sessions": list(frame.session_end_date.unique()), "roll_sessions": []}
    data = R.MinuteData(frame)
    one = R.ReplayEngine(data, CONFIG, info)
    while not one.done:
        one.step(1)
    seven = R.ReplayEngine(data, CONFIG, info, retain_events=True)
    while not seven.done:
        seven.step(7)
    assert one.chain == seven.chain == R.ReplayEngine(data, CONFIG, info).run().chain


def test_comparison_with_a_saved_run_detects_a_changed_field():
    engine = run(sessions_frame(edits={(DAY, "10:30"): {"high": 20021.0}}), LONG)
    result = engine.result()
    clean = {**result, "trades": [R.strip_replay_fields(t) for t in result["trades"]]}
    assert R.compare_with_batch(result, clean) == []
    tampered = {**clean, "trades": [{**clean["trades"][0], "entry": clean["trades"][0]["entry"] + .25}]}
    assert [d["field"] for d in R.compare_with_batch(result, tampered)] == ["entry"]


def test_replay_is_simulation_only():
    assert R.BROKER_EXECUTION_ENABLED is False
