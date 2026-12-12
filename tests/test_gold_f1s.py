"""Prerequisites P1-P3 of the draft F1-scaled exits preregistration. Synthetic data only; nothing is registered or run."""

import math

import numpy as np

import pandas as pd
import pytest

from src.backtest.gold import delayed_replay as dr, f1_features as ff, f1_provider as fp, f1s_exits as fx, replay_gold as rg
from src.backtest.gold import session_engine as se, session_hypotheses as hy
from tests.test_gold_replay import frame_of
from tests.test_gold_session_engine import DAYS, build

ET = "America/New_York"
COEF = {"dir_mean": [0.0] * 6, "dir_sd": [1.0] * 6, "dir_coef": [0.0] * 6, "dir_intercept": 0.0, "b3_coef": 0.0, "b3_intercept": 0.0,
        "dev_up_rate": 0.5, "mag_beta": [math.log(0.01), 0.0, 0.0, 0.0, 0.0, 0.0], "m1_mean": 0.0, "m3_c": 0.0}


def horizon_gap():
    s = DAYS[-1]
    return s, {se.at(s, "10:00", ET) + i * se.MIN for i in range(30)}


# --- P1: fixed-risk ledger -----------------------------------------------------------------------------------------
def test_ledger_ignores_account_closure_and_uses_a_fresh_cap():
    data = rg.GoldMinuteData(frame_of(build(DAYS)))
    frozen = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal")
    frozen.account.status = "BREACHED"
    frozen.run()
    assert frozen.decisions and {d["disposition"] for d in frozen.decisions} == {"ACCOUNT_CLOSED"}
    ledger = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1")
    ledger.account.status = "BREACHED"
    ledger.run()
    assert ledger.decisions and all(d["disposition"] != "ACCOUNT_CLOSED" and d["risk_cap"] == 250.0 for d in ledger.decisions)
    assert ledger.snapshot()["account_mode"] == "fixed_risk_ledger_v1"
    with pytest.raises(ValueError):
        rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="nope")


def test_default_account_mode_leaves_the_config_and_chain_alone():
    data = rg.GoldMinuteData(frame_of(build(DAYS)))
    a = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal").run()
    b = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="frozen_research_v1").run()
    c = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1").run()
    assert a.chain == b.chain and "account_mode" not in a.config and c.chain != a.chain


# --- P2: causal provider -------------------------------------------------------------------------------------------
def test_provider_forecasts_a_session_whose_horizon_has_a_gap():
    s, gap = horizon_gap()
    m = build(DAYS, drop=gap)
    rows, skipped = ff.dataset(m, DAYS, set(DAYS), set())
    assert skipped.get(s) == "HORIZON_COVERAGE"            # the evaluation data set filters on the outcome window
    p = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    assert s in p.forecasts                                  # the trading provider does not
    assert abs(p.forecasts[s]["expected_range"] - 0.01 * p.forecasts[s]["p0"]) < 1e-9
    assert p.forecasts[s]["max_input_ts_ns"] < se.at(s, "08:20", ET)


def test_provider_returns_nothing_before_0820():
    m = build(DAYS)
    p = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    s = DAYS[-1]
    t = se.at(s, "08:20", ET)
    assert p.at(s, t - se.MIN) is None and p.at(s, None) is None and p.at(s, t) is not None


def test_provider_matches_the_truncated_market_used_by_the_forward_replay():
    s, gap = horizon_gap()
    m = build(DAYS, drop=gap)
    p = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    frame = frame_of(m)
    cut = dr.truncated(frame, s)
    mt = se.Market(cut, pd.DataFrame({"session": sorted(cut.session.unique())}))
    covered = [x for x in mt.order if x < s and ff.horizon_stats(mt, x) is not None]
    row, _ = ff.build_row(mt, s, set(), covered)
    assert row is not None and abs(math.log(p.forecasts[s]["expected_range"] / row["p0"]) - math.log(0.01)) < 1e-12
    assert p.forecasts[s]["p0"] == row["p0"] and p.forecasts[s]["max_input_ts_ns"] == row["max_input_ts_ns"]


def test_provider_respects_calendar_eligibility():
    m = build(DAYS)
    p = fp.F1CausalProvider(m, COEF, set(), set(DAYS[:-1]))
    assert DAYS[-1] not in p.forecasts and p.skipped[DAYS[-1]] == "NOT_ELIGIBLE_SESSION"


# --- P3: forecast-scaled exits ---------------------------------------------------------------------------------------
class StubProvider:
    def __init__(self, rng):
        self.rng = rng

    def at(self, s, now):
        return None if self.rng is None else {"expected_range": self.rng}


class StubBase:
    ID = "GX"

    def __init__(self, direction):
        self.d = direction

    def signal(self, m, s):
        return "SIGNAL", se.Signal(self.d, 0, 3000.0, lambda e: e - self.d * 1.0, hy.r_target(2), 1, 100.0, {"x": 1})


class StubMarket:
    now_ns = 1


@pytest.mark.parametrize("d", [1, -1])
def test_scaled_stop_and_target_follow_the_formula(d):
    w = fx.ForecastScaledExits(StubBase(d), StubProvider(30.0), k=0.2)
    reason, sig = w.signal(StubMarket(), "2025-01-02")
    e = 3000.05
    assert reason == "SIGNAL" and sig.detail["f1s"] == "APPLIED" and w.ID == "TF-GOLD-SESSION-GX-F1S-v1"
    stop = sig.stop(e)
    assert stop == se.away(e - d * 6.0, e) and d * (e - stop) >= 6.0 - 1e-9
    assert sig.target(e, stop) == hy.r_target(2)(e, stop)
    assert (sig.direction, sig.signal_end, sig.plan_entry, sig.time_exit, sig.volume) == (d, 0, 3000.0, 1, 100.0)


def test_no_forecast_falls_back_to_the_base_rules_and_is_counted():
    base = StubBase(1)
    w = fx.ForecastScaledExits(base, StubProvider(None), k=0.2)
    _, sig = w.signal(StubMarket(), "2025-01-02")
    assert sig.detail["f1s"] == "FALLBACK_NO_FORECAST" and "2025-01-02" in w.fallback
    assert sig.stop(3000.0) == 2999.0
    with pytest.raises(ValueError):
        fx.ForecastScaledExits(base, StubProvider(1.0), k=0)


def test_engine_sizes_from_the_scaled_stop_and_stays_causal():
    m = build(DAYS)
    data = rg.GoldMinuteData(frame_of(m))
    provider = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    rules = fx.ForecastScaledExits(hy.G4, provider, k=0.1)       # G4 decides at 08:21, after the forecast
    eng = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", rules=rules, strategy_id=rules.ID)
    eng.run()
    assert eng.decisions and set(rules.applied) == {d["session"] for d in eng.decisions}
    for d in eng.decisions:
        dist = rules.applied[d["session"]]
        stop = se.away(d["limit"] - d["direction"] * dist, d["limit"])
        assert d["per_contract_risk"] == pytest.approx((d["direction"] * (d["limit"] - stop) + 3 * se.TICK) * se.POINT + eng.fee)
    assert eng.snapshot()["strategy_id"] == "TF-GOLD-SESSION-G4-F1S-v1"
    # Look-ahead: a run truncated mid-way agrees with the full run at the same clock.
    frame = frame_of(m)
    cut = data.session_start[DAYS[-1]] + 600
    part = rg.GoldReplayEngine(rg.GoldMinuteData(frame.iloc[:cut]), "G4", DAYS[20:], "causal",
                               rules=fx.ForecastScaledExits(hy.G4, provider, k=0.1), strategy_id=rules.ID)
    part.step(cut)
    ref = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", rules=fx.ForecastScaledExits(hy.G4, provider, k=0.1), strategy_id=rules.ID)
    ref.step(cut)
    assert part.chain == ref.chain


# --- P4: forward release calendar (draft) ----------------------------------------------------------------------------
def test_forward_release_calendar_is_weekday_ordered_and_skips_the_holdout():
    from src.backtest.gold import f1_spec, release_calendar as rc
    days = rc.forward_release_days()
    assert days == sorted(days) and len(days) == 28 and days[0] == "2026-11-06" and days[-1] == "2027-12-10"
    assert all(pd.Timestamp(d).dayofweek < 5 for d in days)
    assert not [d for d in rc.announcement_days() if "2026-07-01" <= d <= "2026-10-30"]
    assert set(f1_spec.ANNOUNCEMENT_DAYS) <= rc.announcement_days()
    assert {"2026-12-04", "2026-12-10"} <= rc.announcement_days()     # the first forward release days F1 would mislabel


# --- frozen statistics and decision rules (f1s_analysis) ---------------------------------------------------------------
from src.backtest.gold import f1s_analysis as fa  # noqa: E402


def test_sign_flip_exact_and_monte_carlo():
    assert fa.sign_flip_p([1.0, 1.0, 1.0]) == pytest.approx(1 / 8)          # only the all-plus pattern reaches the observed mean
    assert fa.sign_flip_p([1.0, -1.0]) == pytest.approx(3 / 4)
    big = [0.5] * 30
    assert fa.sign_flip_p(big, draws=2000) == pytest.approx(1 / 2001, abs=1e-12)
    assert math.isnan(fa.sign_flip_p([]))


def test_drawdown_and_bootstrap():
    assert fa.max_drawdown([1, -2, 1, -1, 3]) == 2.0
    lo, hi = fa.bootstrap_ci([1.0] * 10)
    assert lo == hi == 1.0


def trade(s, r, q=1, risk=100.0, reason="TARGET"):
    return {"session": s, "net_r": r, "net_pnl": r * risk, "quantity": q, "initial_risk_usd": risk, "exit_reason": reason}


def test_paired_uses_only_forecast_sessions_filled_in_both_arms():
    o = [trade("a", -1.0), trade("b", 0.5), trade("c", 1.0)]
    v = [trade("a", 0.0), trade("b", 1.0), trade("d", 2.0)]
    p = fa.paired(o, v, {"a", "b", "c", "d"}, stress_per_contract=0.0)
    assert p["sessions"] == ["a", "b"] and p["primary"]["mean_diff_r"] == pytest.approx(0.75)
    assert p["unpaired"] == {"only_O": ["c"], "only_V": ["d"]}
    q = fa.paired(o, v, {"b"}, stress_per_contract=0.0)
    assert q["sessions"] == ["b"]
    s = fa.paired([trade("a", 0.0, q=2)], [trade("a", 0.0, q=1)], {"a"}, stress_per_contract=10.0)
    assert s["stress"]["mean_diff_r"] == pytest.approx(-0.1 + 0.2)      # stress costs scale with contracts, in R


def test_stage_d_gate_needs_both_cost_levels_and_no_worse_drawdown():
    base = {"n_paired": 5, "primary": {"mean_diff_r": 0.1}, "stress": {"mean_diff_r": 0.05},
            "arm_V": {"base": {"max_drawdown_r": 2.0}}, "arm_O": {"base": {"max_drawdown_r": 2.5}}}
    assert fa.stage_d_gate(base) == "PROCEED_TO_CONFIRMATION"
    assert fa.stage_d_gate({**base, "stress": {"mean_diff_r": -0.01}}) == "CLOSED_NO_IMPROVEMENT"
    assert fa.stage_d_gate({**base, "arm_V": {"base": {"max_drawdown_r": 3.0}}}) == "CLOSED_NO_IMPROVEMENT"
    assert fa.stage_d_gate({**base, "n_paired": 0}) == "CLOSED_NO_IMPROVEMENT"


def test_stage_c_verdicts():
    p = {"n_paired": 80, "primary": {"p_one_sided": 0.01}, "secondary_v_stress_vs_zero": {"p_one_sided": 0.02},
         "arm_V": {"base": {"max_drawdown_r": 1.0}}, "arm_O": {"base": {"max_drawdown_r": 2.0}}}
    assert fa.stage_c_verdict(p, True) == "EDGE_CONFIRMED"
    assert fa.stage_c_verdict(p, False) == "IMPROVEMENT_CONFIRMED"
    assert fa.stage_c_verdict({**p, "primary": {"p_one_sided": 0.2}}, True) == "NOT_CONFIRMED"
    assert fa.stage_c_verdict({**p, "n_paired": 79}, True) == "INCONCLUSIVE_SAMPLE"


def test_signal_geometry_executes_nothing_and_feeds_k():
    m = build(DAYS)
    data = rg.GoldMinuteData(frame_of(m))
    geo = fa.signal_geometry(data, "G4", DAYS[20:])
    assert geo and all(g["distance"] > 0 for g in geo)
    provider = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    k, rows = fa.k_from(geo, provider)
    expect = float(f"{float(np.median([g['distance'] / provider.forecasts[g['session']]['expected_range'] for g in geo])):.3g}")
    assert k == expect and len(rows) == len(geo)
    for arm in ("O", "V"):
        eng, _ = fa.run_arm(data, DAYS[20:], arm, provider, 0.2, "fixed_risk_ledger_v1")
        assert eng.cursor == data.n


# --- candidate entry filter (engineering only) -------------------------------------------------------------------------
from src.backtest.gold import entry_filters as ef  # noqa: E402


class TableProvider:
    def __init__(self, logs):
        self.forecasts = {s: {"session": s, "log_range": v, "expected_range": 1.0} for s, v in logs.items()}

    def __call__(self, s):
        return self.forecasts.get(s)


def test_quiet_filter_uses_only_earlier_sessions_and_skips_without_history():
    days = [f"2025-01-{d:02d}" for d in range(1, 31)]
    logs = {s: float(i) for i, s in enumerate(days)}          # rising forecasts
    p = TableProvider(logs)
    f = ef.F1QuietDayFilter(p, window=20)
    assert f.threshold(days[19]) is None and f.threshold(days[20]) == pytest.approx(np.percentile(range(20), 100 / 3))
    p.forecasts[days[29]]["log_range"] = -99.0                  # a later session's value must not move an earlier threshold
    assert f.threshold(days[25]) == pytest.approx(np.percentile(range(5, 25), 100 / 3))

    class Eng:
        current_forecast = None
    e = Eng()
    assert f.review(e, {"session": days[25]}, {}) == "NO_FORECAST"
    e.current_forecast = p.forecasts[days[25]]
    assert f.review(e, {"session": days[25]}, {}) == "NOT_QUIET"           # 25 is above the earlier values
    e.current_forecast = {"session": days[25], "log_range": 0.0}
    assert f.review(e, {"session": days[25]}, {}) is None
    e.current_forecast = p.forecasts[days[5]]
    assert f.review(e, {"session": days[5]}, {}) == "HISTORY"


def test_quiet_filter_in_the_engine_sees_the_forecast_only_after_0820():
    m = build(DAYS)
    data = rg.GoldMinuteData(frame_of(m))
    provider = fp.F1CausalProvider(m, COEF, set(), set(DAYS))
    flt = ef.F1QuietDayFilter(provider, window=20, percentile=99.0)
    eng = rg.GoldReplayEngine(data, "G4", DAYS[20:], "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=flt)
    eng.run()
    assert eng.decisions and set(flt.log) == {d["session"] for d in eng.decisions}
    assert all("threshold" in v or v["skip"] == "HISTORY" for v in flt.log.values())
    assert eng.snapshot()["entry_policy"] == "f1_quiet_p99.0_w20_v1"
