"""gold_imom_v1 on synthetic minutes only (GOLD-IMOM-SPEC-v1). No market data is read."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.backtest.gold import imom_analysis as ia, imom_rules as ir, replay_gold as rg
from src.backtest.gold.session_engine import ET, at, away, ticks

FEE = 1.92


def frame(days: dict, contract="GCG9", vol=1000.0, drop=(), vol_at=None):
    """days: session -> (signal_close, open_1300, close_1329) or a callable minute->price. Minutes 12:00-13:59 ET."""
    rows = []
    for s, spec_ in days.items():
        if callable(spec_):
            path = [spec_(k) for k in range(120)]
        else:
            sig, o, c = spec_
            path = [sig] * 60 + [o + (c - o) * k / 29 for k in range(30)] + [c] * 30
        prev = path[0]
        con = contract(s) if callable(contract) else contract
        for k, p in enumerate(path):
            hhmm = f"{12 + k // 60:02d}:{k % 60:02d}"
            if (s, hhmm) in drop:
                prev = p
                continue
            o = prev if k else p
            v = vol_at(s, hhmm) if vol_at else vol
            rows.append({"ts_ns": at(s, hhmm, ET), "session": s, "contract": con, "open": ticks(o), "high": ticks(max(o, p)), "low": ticks(min(o, p)),
                         "close": ticks(p), "volume": v})
            prev = p
    return pd.DataFrame(rows).sort_values("ts_ns").reset_index(drop=True)


def run(gc, mgc=None, evaluation=None, **kw):
    g = rg.GoldMinuteData(gc)
    x = rg.GoldMinuteData(mgc) if mgc is not None else g
    ev = evaluation or sorted(set(gc.session))[1:]
    return ir.ImomEngine(g, x, ev, **kw).run()


def test_long_and_short_follow_the_sign_of_r_rod_and_exit_at_the_1329_close():
    days = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1803.0), "2019-03-08": (1799.0, 1799.0, 1797.0)}
    e = run(frame(days), liquidity_cap=False)
    t = {x["session"]: x for x in e.trades}
    assert t["2019-03-07"]["direction"] == 1 and t["2019-03-08"]["direction"] == -1     # 1801 > 1800 (prior 13:29); 1799 < 1803
    long = t["2019-03-07"]
    assert long["entry"] == ticks(1801.0 + 0.1) and long["exit"] == ticks(1803.0 - 0.1) and long["exit_reason"] == "TIME_EXIT"
    assert long["entry_time"][11:16] == "13:00" and long["exit_time"][11:16] == "13:29" and long["quantity"] == 1
    assert math.isclose(long["net_pnl"], (long["exit"] - long["entry"]) * 10 - FEE)
    assert math.isclose(e.strategy.log["2019-03-07"]["r_rod"], 1801.0 / 1800.0 - 1)


def test_daylight_saving_sessions_both_trade_at_1300_et():
    days = {"2019-03-08": (1800, 1800, 1800.0), "2019-03-11": (1801.0, 1801.0, 1802.0)}     # EST then EDT
    e = run(frame(days), liquidity_cap=False)
    assert [x["entry_time"][11:16] for x in e.trades] == ["13:00"] and e.trades[0]["entry_time"].endswith("-04:00")


def test_zero_missing_and_other_contract_sessions_do_not_trade():
    days = {"2019-03-04": (1800, 1800, 1800.0), "2019-03-05": (1800.0, 1800.0, 1801.0), "2019-03-06": (1802.0, 1802.0, 1803.0),
            "2019-03-07": (1804.0, 1804.0, 1805.0), "2019-03-08": (1806.0, 1806.0, 1807.0)}
    drop = {("2019-03-06", "12:59"), ("2019-03-06", "13:29")}
    con = lambda s: "GCJ9" if s == "2019-03-08" else "GCG9"   # noqa: E731
    e = run(frame(days, contract=con, drop=drop), liquidity_cap=False)
    log = e.strategy.log
    assert log["2019-03-05"]["reason"] == "ZERO_SIGNAL"
    assert log["2019-03-06"]["reason"] == "MISSING_SIGNAL_MINUTE"
    assert log["2019-03-07"]["reason"] == "MISSING_REFERENCE"           # the prior session has no 13:29 minute
    assert log["2019-03-08"]["reason"] == "REFERENCE_OTHER_CONTRACT"
    assert e.trades == []


def test_holiday_rule_sessions_are_skipped_as_references():
    # 2019-01-21 (Martin Luther King Jr. Day) is excluded; 2019-01-22 refers to 2019-01-18's 13:29 close.
    days = {"2019-01-18": (1280, 1280, 1280.0), "2019-01-21": (1300, 1300, 1300.0), "2019-01-22": (1290.0, 1290.0, 1291.0)}
    e = run(frame(days), evaluation=["2019-01-22"], liquidity_cap=False)
    assert e.strategy.log["2019-01-22"]["reference_session"] == "2019-01-18" and e.trades[0]["direction"] == 1


def test_liquidity_cap_uses_execution_volume_before_1300():
    days = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1803.0)}
    gc = frame(days)
    thin = frame(days, contract="MGCG9", vol_at=lambda s, hhmm: 19.0 if "12:55" <= hhmm < "13:00" else 1000.0)   # 95 < 100
    ok = frame(days, contract="MGCG9", vol_at=lambda s, hhmm: 20.0 if "12:55" <= hhmm < "13:00" else 1.0)      # 100
    assert run(gc, thin).trades == [] and run(gc, thin).decisions[0]["disposition"] == "LIQUIDITY_CAP_REJECTED"
    assert len(run(gc, ok).trades) == 1
    assert len(run(gc, thin, liquidity_cap=False).trades) == 1


def test_entry_deadline_1305_and_late_fill_still_exits_at_1330():
    days = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1803.0)}
    gc = frame(days)
    late = frame(days, contract="MGCG9", drop={("2019-03-07", f"13:{m:02d}") for m in range(3)})
    none = frame(days, contract="MGCG9", drop={("2019-03-07", f"13:{m:02d}") for m in range(6)})
    t = run(gc, late).trades
    assert len(t) == 1 and t[0]["entry_time"][11:16] == "13:03" and t[0]["exit_time"][11:16] == "13:29" and t[0]["exit_reason"] == "TIME_EXIT"
    e = run(gc, none)
    assert e.trades == [] and e.decisions[0]["disposition"] == "ENTRY_MINUTE_MISSING"


def test_catastrophic_stop_is_075_percent_from_the_actual_entry():
    def crash(k):
        return 1801.0 if k < 60 else 1801.0 - 30.0 * min(1.0, (k - 60) / 20)
    days = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": crash}
    t = run(frame(days), liquidity_cap=False).trades[0]
    stop = away(t["entry"] - 0.0075 * t["entry"], t["entry"])
    assert t["initial_stop"] == stop and t["exit_reason"] == "STOP" and t["exit"] == ticks(stop - 0.1)
    assert t["target"] > 2 * t["entry"] * 0.7      # unreachable sentinel


def test_no_look_ahead_after_1300_and_prefix_chains_match():
    a = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1803.0)}
    b = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1790.0)}
    ea, eb = run(frame(a), liquidity_cap=False), run(frame(b), liquidity_cap=False)
    assert ea.trades[0]["direction"] == eb.trades[0]["direction"] and ea.trades[0]["entry"] == eb.trades[0]["entry"]
    gc = frame(a)
    g = rg.GoldMinuteData(gc)
    for cut in (70, 179, 181, 200):
        ref = ir.ImomEngine(g, g, ["2019-03-07"], liquidity_cap=False)
        ref.step(cut)
        p = rg.GoldMinuteData(gc.iloc[:cut])
        pre = ir.ImomEngine(p, p, ["2019-03-07"], liquidity_cap=False)
        pre.step(cut)
        assert pre.chain == ref.chain


def test_frozen_account_mode_and_offline_recomputation():
    days = {"2019-03-06": (1800, 1800, 1800.0), "2019-03-07": (1801.0, 1801.0, 1803.0), "2019-03-08": (1799.0, 1799.0, 1797.0)}
    gc = frame(days)
    e = run(gc, account_mode="frozen_research_v1", liquidity_cap=False)
    assert len(e.trades) == 2 and e.account.status == "SURVIVED"
    off = ir.r_rod_offline(rg.GoldMinuteData(gc), ir.ImomRule())
    for s, v in e.strategy.log.items():
        assert math.isclose(off[s]["r_rod"], v["r_rod"])


def test_statistics():
    rng = np.random.default_rng(1)
    x = rng.normal(size=2000)
    y = 0.5 * x + rng.normal(size=2000)
    r = ia.newey_west_slope(y, x)
    assert abs(r["b"] - 0.5) < 0.1 and r["p_one_sided"] < 1e-6
    assert ia.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == {"a": 0.03, "b": 0.06, "c": 0.06}
    assert ia.stage_r_verdict(300, 1.0, 0.01) == "INSUFFICIENT_SAMPLE" and ia.stage_r_verdict(400, -0.1, 0.9) == "NOT_REPLICATED"
    assert ia.stage_r_verdict(400, 0.5, 0.2) == "CONSISTENT_NOT_SIGNIFICANT" and ia.stage_r_verdict(400, 0.5, 0.01) == "REPLICATED"
    c = ia.concentration_gate({"2021-01-04": 10.0, "2022-01-04": 10.0, "2023-01-04": 10.0, "2024-01-04": -1.0})
    assert c["passes"] and not ia.concentration_gate({"2021-01-04": 30.0, "2022-01-04": 1.0, "2023-01-04": 1.0})["passes"]
    d = ia.direction_gate({"a": 1.0, "b": -1.0, "c": 1.0}, {"a": 1, "b": -1, "c": 1})
    assert d["passes"] and not ia.direction_gate({"a": 1.0, "b": 1.0}, {"a": 1, "b": 1})["passes"]
    base = dict(prim={"p_one_sided": 0.01, "mean_usd": 2.0, "t": 3.1}, base_mean=4.0, proxy_stress_mean=1.0, concentration={"passes": True},
                direction={"passes": True}, frozen_breached=False, assumption={"within_bounds": True}, eta_p=0.001)
    assert ia.stage_p_verdict(executed=800, eligible=900, **base)["verdict"] == "EDGE_CONFIRMED_HISTORICAL"
    assert ia.stage_p_verdict(executed=800, eligible=900, **base)["strong"]
    assert ia.stage_p_verdict(executed=600, eligible=900, **base)["verdict"] == "INSUFFICIENT_EXECUTION"
    assert ia.stage_p_verdict(executed=690, eligible=800, **base)["verdict"] == "INSUFFICIENT_SAMPLE"
    fail = {**base, "prim": {"p_one_sided": 0.9, "mean_usd": -3.0, "t": -2.0}}
    assert ia.stage_p_verdict(executed=800, eligible=900, **fail)["verdict"] == "GROSS_EFFECT_NOT_ECONOMIC"
    assert ia.stage_p_verdict(executed=800, eligible=900, **{**fail, "eta_p": 0.4})["verdict"] == "NO_EDGE"
