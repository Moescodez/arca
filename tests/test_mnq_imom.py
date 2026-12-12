"""TF-MNQ-IMOM-v1 signal and engine wiring. All prices here are ENGINEERING FIXTURES (made-up bars), never market data."""
from __future__ import annotations

import json
from collections import namedtuple
from datetime import date
from fractions import Fraction

import pandas as pd
import pytest

from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import C1DecisionPolicy, C1Rules
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun, minute_frame
from src.research import mnq_imom as M
from src.research.prospective_futures_collector import _normalize

Bar = namedtuple("Bar", "session contract et_minute iso_end_et open high low close volume")
DAYS = ["2026-11-02", "2026-11-03", "2026-11-04"]


def bar(session, minute, close, contract="NQZ6", volume=100.0):
    return Bar(session, contract, minute, f"{session}T{(minute + 1) // 60:02d}:{(minute + 1) % 60:02d}:00-05:00",
               close, close, close, close, volume)


def feed(strategy, bars):
    events, signals = [], []
    for b in bars:
        s = strategy.on_minute(b, lambda kind, **p: events.append((kind, p)))
        if s:
            signals.append(s)
    return signals, events


def day_bars(session, close_1525, close_1600, contract="NQZ6", volume=100.0):
    out = [bar(session, m, 10000.0, contract, volume) for m in range(919, 924)]
    out.append(bar(session, 924, close_1525, contract, volume))
    out.append(bar(session, 959, close_1600, contract, volume))
    return out


def test_signal_direction_stop_and_limit_from_the_prior_close():
    s = M.IMOMStrategy(DAYS, evaluation_sessions=DAYS[1:])
    signals, _ = feed(s, day_bars(DAYS[0], 10000.0, 10000.0) + day_bars(DAYS[1], 10100.0, 10050.0) + day_bars(DAYS[2], 9990.0, 9990.0))
    up, down = signals
    assert up["direction"] == 1 and up["limit"] == 10100.0 and up["r_rod"] == pytest.approx(0.01)
    assert up["stop"] == 10029.25                                       # 10100 x 0.993 = 10029.3, floored to the grid
    assert up["prior5_volume"] == 500.0
    assert down["direction"] == -1 and down["stop"] == 10060.0          # 9990 x 1.007 = 10059.93, ceiled to the grid
    assert down["prior_close"] == 10050.0


def test_no_trade_without_prior_close_contract_change_or_flat_return():
    s = M.IMOMStrategy(DAYS, evaluation_sessions=DAYS)
    signals, events = feed(s, day_bars(DAYS[0], 10100.0, 10000.0)                       # no prior session seen
                           + day_bars(DAYS[1], 10200.0, 10000.0, contract="NQH7")       # roll: contract changed
                           + day_bars(DAYS[2], 10000.0, 10000.0, contract="NQH7"))      # r_rod == 0
    assert signals == []
    blockers = [p.get("blockers") for k, p in events if k == "RULE_EVAL"]
    assert ["NO_PRIOR_CLOSE"] in blockers and ["CONTRACT_CHANGE"] in blockers


def test_not_an_evaluation_session_gives_no_signal():
    s = M.IMOMStrategy(DAYS, evaluation_sessions=[DAYS[2]])
    signals, _ = feed(s, day_bars(DAYS[0], 10000.0, 10000.0) + day_bars(DAYS[1], 10100.0, 10000.0))
    assert signals == []


def test_control_and_long_trade_only_where_imom_trades_with_the_same_orders():
    bars = day_bars(DAYS[0], 10000.0, 10000.0) + day_bars(DAYS[1], 9900.0, 10000.0) + day_bars(DAYS[2], 10000.0, 10000.0)
    imom = feed(M.IMOMStrategy(DAYS), bars)[0]
    ctrl = feed(M.IMOMStrategy(DAYS, mode="CONTROL", seed=20261112), bars)[0]
    long = feed(M.IMOMStrategy(DAYS, mode="LONG"), bars)[0]
    assert [x["session"] for x in imom] == [x["session"] for x in ctrl] == [x["session"] for x in long] == [DAYS[1]]
    assert imom[0]["direction"] == -1 and long[0]["direction"] == 1
    assert ctrl[0]["direction"] == M.control_direction(20261112, DAYS[1]) and ctrl[0]["limit"] == imom[0]["limit"]
    assert M.control_direction(20261112, DAYS[1]) == M.control_direction(20261112, DAYS[1])     # deterministic
    with pytest.raises(ValueError):
        M.IMOMStrategy(DAYS, mode="CONTROL")


def test_causal_later_minutes_do_not_change_the_signal():
    base = day_bars(DAYS[0], 10000.0, 10000.0) + day_bars(DAYS[1], 10100.0, 10000.0)
    later = base[:-1] + [bar(DAYS[1], 959, 1.0)]                      # only the post-signal 16:00 close differs
    assert feed(M.IMOMStrategy(DAYS), base)[0] == feed(M.IMOMStrategy(DAYS), later)[0]


# ------------------------------------------------------------------ through the pinned engine

def provider_rows(day: str, path) -> pd.DataFrame:
    et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
    closes = [path(i) for i in range(390)]
    opens = [closes[0]] + closes[:-1]
    return pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": opens,
                         "high": [max(o, c) + 0.25 for o, c in zip(opens, closes)], "low": [min(o, c) for o, c in zip(opens, closes)],
                         "close": closes, "volume": 1000, "session_end_date": day, "ticker": "NQZ6", "transactions": 10,
                         "dollar_volume": 1.0})


def test_end_to_end_long_fills_at_the_limit_and_is_flat_at_1555(tmp_path):
    spec, _ = M.load_spec()
    flat_day = lambda i: 12000.0                                        # noqa: E731  (2019-2022-like level: 0.70% stop fits the $250 cap)
    rising = lambda i: 12000.0 + 0.25 * max(0, i - 300)                 # rises from 14:30 ET, a tick a minute
    frames = [_normalize(provider_rows(DAYS[0], flat_day), "NQZ6", date.fromisoformat(DAYS[0]))[0],
              _normalize(provider_rows(DAYS[1], rising), "NQZ6", date.fromisoformat(DAYS[1]))[0]]
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    rules = C1Rules(**spec["sizing_layers"]["Q1"]["rules"])
    run = PaperRun(run_id="imom-test", mode="SYNTHETIC", strategy=M.IMOMStrategy(DAYS[:2], evaluation_sessions=[DAYS[1]]),
                   strategy_config={"id": "imom-test"}, symbol="MNQ", journal_path=tmp_path / "j.jsonl",
                   calendar=tr.Calendar("synthetic test calendar"), kill_path=tmp_path / "KILL",
                   feed={"kind": "synthetic", "sessions": DAYS[:2]}, rewards=[Fraction(1000)], slip_ticks=1,
                   entry_eligible_bars=3, flat_et_minute=955, evaluation_sessions=[DAYS[1]],
                   policy=C1DecisionPolicy(tick=0.25, point_value=2.0, fee=1.22, rules=rules), entry_kind="LIMIT",
                   account_factory=M.account_for(spec["sizing_layers"]["Q1"]))
    run.run(data)
    report = build(tmp_path / "j.jsonl")
    trades = [t for arm in report["arms"].values() for t in arm["trades"]]
    assert len(trades) == 1
    t = trades[0]
    assert t["side"] == 1 and t["quantity"] == 1 and t["exit_kind"] == "flat" and t["exit_tag"] == "FORCED_FLAT"
    assert t["entry_fill"] == t["entry_intended"]                       # filled at the 15:25 limit
    assert t["exit_at_ms"] - t["entry_at_ms"] == 30 * 60 * 1000         # entered at the 15:25 close, flat at 15:55
    assert t["net_cents"] > 0 and t["gross_cents"] == t["net_cents"] + t["fees_cents"]


def test_the_250_cap_refuses_a_0_70_stop_at_2025_prices(tmp_path):
    """Why Stage D lifts its cap: at NQ 20,000 one MNQ risks about $283 with a 0.70% stop."""
    policy = C1DecisionPolicy(tick=0.25, point_value=2.0, fee=1.22, rules=C1Rules(**M.load_spec()[0]["sizing_layers"]["Q1"]["rules"]))
    stop = M.tickround(20000.0 * 0.993, 0.25, 1)
    assert (20000.0 - stop + 3 * 0.25) * 2.0 + 1.22 > 250.0


def test_spec_is_consistent_with_the_module():
    spec, _ = M.load_spec()
    assert spec["strategy"]["stop_fraction"] == M.STOP_FRACTION and spec["strategy"]["flat_et_minute"] == 955
    assert set(spec["trials"]) and all(t["run"] in spec["runs"] for t in spec["trials"].values())
    assert spec["sizing_layers"]["Q1"]["rules"]["max_quantity"] == 1 and spec["sizing_layers"]["Q1"]["rules"]["risk_cap_usd"] == 250.0
    assert json.dumps(spec).count("2023-11-01") == 1                   # A1's window appears only in the never-used list


# ------------------------------------------------------------------ v2 (TF-MNQ-IMOM-v1-TECHNICAL-FAILURE-1)

def _engine_run(tmp_path, path_day2, spec_path, mode="IMOM"):
    spec, _ = M.load_spec(spec_path)
    frames = [_normalize(provider_rows(DAYS[0], lambda i: 12000.0), "NQZ6", date.fromisoformat(DAYS[0]))[0],
              _normalize(provider_rows(DAYS[1], path_day2), "NQZ6", date.fromisoformat(DAYS[1]))[0]]
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    run = PaperRun(run_id="imom-v2-test", mode="SYNTHETIC", strategy=M.IMOMStrategy(DAYS[:2], mode=mode, seed=20261112, evaluation_sessions=[DAYS[1]]),
                   strategy_config={"id": "imom-v2-test"}, symbol="MNQ", journal_path=tmp_path / "j.jsonl",
                   calendar=tr.Calendar("synthetic test calendar"), kill_path=tmp_path / "KILL", feed={"kind": "synthetic", "sessions": DAYS[:2]},
                   rewards=[Fraction(x) for x in spec["runs"]["e_s1"]["rewards"]], slip_ticks=1, entry_eligible_bars=3, flat_et_minute=955,
                   evaluation_sessions=[DAYS[1]], entry_kind="LIMIT", account_factory=M.account_for(spec["sizing_layers"]["Q1"]),
                   policy=C1DecisionPolicy(tick=0.25, point_value=2.0, fee=1.22, rules=C1Rules(**spec["sizing_layers"]["Q1"]["rules"])))
    run.run(data)
    report = build(tmp_path / "j.jsonl")
    return [t for arm in report["arms"].values() for t in arm["trades"]], report


def test_v2_short_signal_trades_and_is_flat_at_1555(tmp_path):
    """The v1 defect: a 1000R short target is a negative price and was refused. v2's 50R target is valid."""
    falling = lambda i: 12000.0 - 0.25 * max(0, i - 300)                # falls from 14:30 ET, a tick a minute
    trades, report = _engine_run(tmp_path, falling, M.SPECS["v2"])
    assert len(trades) == 1, report["arms"]
    t = trades[0]
    assert t["side"] == -1 and t["exit_tag"] == "FORCED_FLAT" and t["exit_at_ms"] - t["entry_at_ms"] == 30 * 60 * 1000
    assert t["net_cents"] > 0 and t["target"] > 0                       # target is a valid (positive) price, never reached


def test_v1_spec_reproduces_the_recorded_defect_and_v2_does_not(tmp_path):
    falling = lambda i: 12000.0 - 0.25 * max(0, i - 300)               # noqa: E731
    (tmp_path / "v1").mkdir()
    trades_v1, report_v1 = _engine_run(tmp_path / "v1", falling, M.SPECS["v1"])
    assert trades_v1 == []                                              # v1: the short is refused as INVALID_SIGNAL
    decisions = [a.get("decisions") for a in report_v1["arms"].values()]
    assert any("INVALID_SIGNAL" in k for d in decisions if d for k in d)


def test_v2_gate_fill_rate_is_over_accepted_orders():
    spec, _ = M.load_spec(M.SPECS["v2"])
    trial = spec["stage_D_gate"]["trial"]
    trade = {"exit_kind": "flat", "session": "2025-05-01", "net_cents": 1000, "fees_cents": 122, "side": 1}
    reports = {spec["trials"][trial]["run"]: ("rid", {"arms": {"rid:R50": {"trades": [trade] * 3, "decisions": {"ACCEPTED": 4, "INVALID_SIGNAL: x": 6},
                                                                          "halted": None, "stats": {"max_closed_trade_drawdown_cents": 0}}}})}
    gate = M.stage_d_gate(spec, reports, ["2025-05-01"], signals=10)
    assert gate["accepted_orders"] == 4 and gate["fill_rate"] == 0.75 and gate["mean_gross_usd"] == 11.22 and gate["decision"] == "GO"
