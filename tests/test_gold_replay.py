"""Gold event-clock replay: data validation, gaps, look-ahead isolation. Synthetic only."""

import pandas as pd
import pytest

from src.backtest import replay_engine as base
from src.backtest.gold import replay_gold as rg, session_engine as se
from tests.test_gold_session_engine import DAYS, build


def frame_of(m):
    rows = []
    for s in m.order:
        d = m.data[s]
        rows.append(pd.DataFrame({"ts_ns": d["ts_ns"], "session": s, "contract": d["contract"], "open": d["open"], "high": d["high"],
                                  "low": d["low"], "close": d["close"], "volume": d["volume"]}))
    return pd.concat(rows, ignore_index=True)


def test_gaps_are_detected_never_filled_and_bad_bars_rejected():
    s = DAYS[-1]
    a = se.at(s, "09:00", "America/New_York")
    f = frame_of(build(DAYS, drop={a + i * se.MIN for i in range(3)}))
    data = rg.GoldMinuteData(f)
    assert data.n == len(f) and list(data.gaps.values()) == [3]
    bad = f.copy(); bad.loc[5, "ts_ns"] = bad.loc[4, "ts_ns"]
    with pytest.raises(base.ReplayDataError):
        rg.GoldMinuteData(bad)
    outside = f.copy(); outside.loc[0, "ts_ns"] -= 60 * se.MIN
    with pytest.raises(base.ReplayDataError, match="OUTSIDE"):
        rg.GoldMinuteData(outside)


def test_strategy_store_only_holds_pushed_minutes_and_display_refuses_future():
    f = frame_of(build(DAYS))
    data = rg.GoldMinuteData(f)
    eng = rg.GoldReplayEngine(data, "G1", DAYS[20:], "causal")
    eng.step(500)
    store = eng.strategy.market.view()
    assert sum(len(v["ts_ns"]) for v in store.data.values()) == 500
    with pytest.raises(base.FutureAccessError):
        eng.visible_minutes(0, 501)
    assert len(eng.visible_minutes(0, 500)) == 500


def test_replay_runs_every_hypothesis_on_synthetic_bars():
    f = frame_of(build(DAYS))
    data = rg.GoldMinuteData(f)
    for hid in ("G1", "G2", "G3", "G4", "G5", "G6"):
        eng = rg.GoldReplayEngine(data, hid, DAYS[20:], "causal").run()
        assert eng.cursor == data.n and eng.day_closed


def test_exit_policy_moves_stop_for_later_minutes_only_and_forecast_waits_for_0820():
    f = frame_of(build(DAYS))
    data = rg.GoldMinuteData(f)
    seen = []

    class Recorder(rg.ExitPolicy):
        name = "recorder_test"

        def on_minute(self, engine, position, minute):
            seen.append((minute.start_utc, engine.clock_utc))   # called after the minute closed
            assert engine.clock_utc == minute.start_utc + 60

    fired = []
    eng = rg.GoldReplayEngine(data, "G6", DAYS[20:], "causal", exit_policy=Recorder(),
                              forecast_provider=lambda s: fired.append(s) or {"expected_range": 1.0})
    eng.retain_events = True
    eng.run()
    fc = [e for e in eng.events if e["type"] == "FORECAST"]
    assert len(fc) == len(DAYS[20:]) and all(e["at"][11:16] >= "08:20" for e in fc)
    default = rg.GoldReplayEngine(data, "G6", DAYS[20:], "causal").run()
    assert [t["exit_time"] for t in default.trades] == [t["exit_time"] for t in eng.trades]



def test_entry_policy_filters_or_lowers_quantity_and_sees_only_emitted_forecasts():
    # Synthetic G4 signals at 08:21 ET are sized (10 contracts) and reach the policy; fills later fail on target
    # geometry, which does not matter here. The test is about the decision path only.
    data = rg.GoldMinuteData(frame_of(build(DAYS)))
    base_run = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal")
    base_run.retain_events = True
    base_run.run()
    sized = [d for d in base_run.decisions if d["disposition"] != "RISK_OR_LIQUIDITY_CAP"]
    assert sized and all(d["planned_quantity"] == 10 for d in sized)
    assert base_run.snapshot()["entry_policy"] == "allow_all_compat_v1"

    seen = []

    class SkipAll(rg.EntryPolicy):
        name = "skip_all_test"

        def review(self, engine, signal, decision):
            seen.append(engine.current_forecast)
            return "test"

    eng = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", forecast_provider=lambda s: {"session": s}, entry_policy=SkipAll())
    eng.retain_events = True
    eng.run()
    assert {d["disposition"] for d in eng.decisions} == {"ENTRY_FILTERED:test"}
    assert not [e for e in eng.events if e["type"] == "ORDER_SUBMITTED"]
    assert eng.snapshot()["entry_policy"] == "skip_all_test"
    # G4 decides at 08:21, after the 08:20 forecast, so the policy sees that session's forecast and no other.
    assert [fc["session"] for fc in seen] == [d["session"] for d in eng.decisions]

    class One(rg.EntryPolicy):
        def review(self, engine, signal, decision):
            decision["planned_quantity"] = 1

    one = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", entry_policy=One())
    one.retain_events = True
    one.run()
    orders = [e for e in one.events if e["type"] == "ORDER_SUBMITTED"]
    assert orders and all(e["quantity"] == 1 for e in orders)

    class Raise(rg.EntryPolicy):
        def review(self, engine, signal, decision):
            decision["planned_quantity"] += 1

    with pytest.raises(ValueError, match="only lower"):
        rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", entry_policy=Raise()).run()


def test_causal_coverage_ignores_gaps_after_the_decision_and_oracle_does_not():
    # G4 decides at 08:21 ET; its frozen gap window runs 08:16-11:00. A 10-minute gap at 09:30 lies after the decision.
    s = DAYS[-1]
    gap = {se.at(s, "09:30", "America/New_York") + i * se.MIN for i in range(10)}
    m = build(DAYS, drop=gap)
    data = rg.GoldMinuteData(frame_of(m))
    oracle = rg.GoldReplayEngine(data, "G4", DAYS[20:], "oracle", rg.oracle_from(m)).run()
    causal = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal").run()
    assert oracle.strategy.final_reason[s] == "GAP_RULE"
    assert causal.strategy.final_reason[s] != "GAP_RULE"
    assert s not in {d["session"] for d in oracle.decisions} and s in {d["session"] for d in causal.decisions}


def test_causal_coverage_is_stricter_when_the_gap_falls_in_the_known_prefix():
    # 2 missing minutes at 08:16-08:17: the oracle sees 162 of 164 window minutes (>= 98%) and admits the session;
    # at the 08:21 decision only 3 of the 5 known minutes exist, so the causal rule refuses it. Both directions matter.
    s = DAYS[-1]
    gap = {se.at(s, "08:16", "America/New_York") + i * se.MIN for i in range(2)}
    m = build(DAYS, drop=gap)
    data = rg.GoldMinuteData(frame_of(m))
    oracle = rg.GoldReplayEngine(data, "G4", DAYS[20:], "oracle", rg.oracle_from(m)).run()
    causal = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal").run()
    assert oracle.strategy.final_reason[s] != "GAP_RULE"
    assert causal.strategy.final_reason[s] == "GAP_RULE"


def test_clock_market_never_returns_an_unfinished_five_minute_bar():
    s = DAYS[-1]
    a = se.at(s, "08:00", "America/New_York")
    f = frame_of(build(DAYS, drop={a + 9 * se.MIN}))           # 08:09 missing, so the clock lands at 08:11 mid-bar
    data = rg.GoldMinuteData(f)
    cm = rg.ClockMarket()
    for i in range(data.n):
        bar = data.bar(i)
        cm.push(bar)
        if bar.session == s and bar.iso_et[11:16] == "08:10":
            cm.now_ns = (bar.start_utc + 60) * 1_000_000_000
            bars = cm.view().bars5(s, a, a + 30 * se.MIN)
            assert bars and all(b["end"] <= cm.now_ns for b in bars)
            assert max(b["end"] for b in bars) == a + 10 * se.MIN   # 08:05-08:10 is done; 08:10-08:15 is still forming
            break
    else:
        raise AssertionError("minute not reached")


def test_causal_runs_are_deterministic_with_gaps():
    s = DAYS[-1]
    gap = {se.at(s, "09:30", "America/New_York") + i * se.MIN for i in range(10)}
    data = rg.GoldMinuteData(frame_of(build(DAYS, drop=gap)))
    a = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal").run()
    b = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal").run()
    assert a.chain == b.chain and a.decisions == b.decisions
