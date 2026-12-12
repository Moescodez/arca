"""gold_dual_stream_v1 (GOLD-G3-QUIET-SPEC-v2, Part B). Synthetic data only."""

import math

import pandas as pd

from src.backtest.gold import f1_provider as fp, f1s_exits as fx, replay_dual as rd, replay_gold as rg, session_engine as se, session_hypotheses as hy
from tests.test_gold_replay import frame_of
from tests.test_gold_session_engine import DAYS, build

ET = "America/New_York"
COEF = {"dir_mean": [0.0] * 6, "dir_sd": [1.0] * 6, "dir_coef": [0.0] * 6, "dir_intercept": 0.0, "b3_coef": 0.0, "b3_intercept": 0.0,
        "dev_up_rate": 0.5, "mag_beta": [math.log(0.01), 0.0, 0.0, 0.0, 0.0, 0.0], "m1_mean": 0.0, "m3_c": 0.0}


def rules(m):
    # G4 signals at 08:21 on synthetic bars; scaled exits give valid targets so orders fill and manage
    return fx.ForecastScaledExits(hy.G4, fp.F1CausalProvider(m, COEF, set(), set(DAYS)), k=0.1)


def run_single(m, data, **kw):
    return rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1", rules=rules(m), strategy_id="T", **kw).run()


def run_dual(m, sig, exe, **kw):
    return rd.DualStreamEngine(sig, exe, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1", rules=rules(m), strategy_id="T", **kw).run()


def test_identical_streams_reproduce_the_single_stream_engine_exactly():
    m = build(DAYS)
    data = rg.GoldMinuteData(frame_of(m))
    a, b = run_single(m, data), run_dual(m, data, data)
    assert a.trades, "the synthetic run must trade for this test to mean anything"
    assert a.chain == b.chain and a.trades == b.trades and a.decisions == b.decisions
    assert b.unseen_execution_minutes == 0 and b.snapshot()["execution_model"] == "gold_dual_stream_v1"


def test_fills_and_exits_come_from_the_execution_stream():
    m = build(DAYS)
    sig = rg.GoldMinuteData(frame_of(m))
    ef = frame_of(m)
    ef[["open", "high", "low", "close"]] += 0.3                              # execution prices 3 ticks above the signal stream
    exe = rg.GoldMinuteData(ef)
    a, b = run_single(m, sig), run_dual(m, sig, exe)
    assert len(a.trades) == len(b.trades) > 0
    for x, y in zip(a.trades, b.trades):
        assert abs((y["entry"] - x["entry"]) - 0.3) < 1e-9                    # entry priced on the execution minute
        assert y["entry_time"] == x["entry_time"]


def test_missing_execution_minutes_delay_or_reject_the_order():
    m = build(DAYS)
    sig = rg.GoldMinuteData(frame_of(m))
    ef = frame_of(m)
    s = DAYS[-1]
    lo, hi = se.at(s, "08:20", ET), se.at(s, "17:00", ET)
    exe = rg.GoldMinuteData(ef[~((ef.ts_ns >= lo) & (ef.ts_ns < hi))].reset_index(drop=True))   # no execution minutes after 08:20 on the last day
    b = run_dual(m, sig, exe)
    assert s not in {t["session"] for t in b.trades}
    assert {d["disposition"] for d in b.decisions if d["session"] == s} <= {"ENTRY_MINUTE_MISSING", "LIQUIDITY_CAP_REJECTED", "RISK_OR_LIQUIDITY_CAP"}
    assert b.unseen_execution_minutes == 0


def test_liquidity_cap_uses_execution_volume():
    m = build(DAYS)
    sig = rg.GoldMinuteData(frame_of(m))
    ef = frame_of(m)
    ef["volume"] = 1.0                                                     # 5 contracts in five minutes: 1% is 0, so every order is refused
    exe = rg.GoldMinuteData(ef)
    b = run_dual(m, sig, exe)
    assert b.decisions and all(d["disposition"] == "LIQUIDITY_CAP_REJECTED" for d in b.decisions)
    assert set(b.exec_volume_used.values()) == {5.0}


def test_dual_stream_is_causal_under_truncation():
    m = build(DAYS)
    f = frame_of(m)
    sig, exe = rg.GoldMinuteData(f), rg.GoldMinuteData(f.assign(open=f.open + 0.1, high=f.high + 0.1, low=f.low + 0.1, close=f.close + 0.1))
    cut = sig.session_start[DAYS[-1]] + 700
    cut_ts = int(f.ts_ns.iloc[cut])
    ref = rd.DualStreamEngine(sig, exe, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1", rules=rules(m), strategy_id="T")
    ref.step(cut)
    fe = f.assign(open=f.open + 0.1, high=f.high + 0.1, low=f.low + 0.1, close=f.close + 0.1)
    part = rd.DualStreamEngine(rg.GoldMinuteData(f.iloc[:cut]), rg.GoldMinuteData(fe[fe.ts_ns < cut_ts]), "G4", DAYS[20:], "causal",
                               account_mode="fixed_risk_ledger_v1", rules=rules(m), strategy_id="T")
    part.step(cut)
    assert part.chain == ref.chain and part.trades == ref.trades
    assert isinstance(pd.Timestamp(cut_ts), pd.Timestamp)
