"""RISKPLAN1-DEEP — deep risk plan engine tests."""

from __future__ import annotations

import pandas as pd

from src.processors.indicators import IndicatorSnapshot
from src.research.risk_plan_engine import (
    apply_deep_risk_plan_to_record,
    build_deep_risk_plan,
    build_invalidation_candidates,
    build_target_candidates,
    resolve_effective_bias,
)


def _snap(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="TEST",
        timeframe="1D",
        price=100.0,
        ema_20=98.0,
        ema_50=95.0,
        ema_200=90.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=99.0,
        atr=2.0,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=97.0,
        fib_50=98.0,
        fib_61_8=99.0,
        pivot_s1=97.0,
        pivot_r1=105.0,
        keltner_upper=103.0,
        keltner_lower=97.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=96.0,
        resistance=112.0,
        date="2026-06-01",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


def _df_with_swings() -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=60, freq="D")
    close = [95 + i * 0.1 for i in range(60)]
    close[-5] = 115  # swing high above price
    close[-1] = 100
    return pd.DataFrame(
        {"Open": close, "High": [c + 1 for c in close], "Low": [c - 1 for c in close], "Close": close, "Volume": [1e6] * 60},
        index=idx,
    )


class TestRiskPlanEngine:
    def test_resistance_target_selected(self):
        snap = _snap(resistance=112.0)
        cands = build_target_candidates(snap, "long", None, None, backtest_ok=True, price=100.0)
        methods = {c.method for c in cands}
        assert "resistance" in methods or "pivot_r1" in methods
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "long", "data_status": "OK"}, snap)
        assert plan.target_price is not None
        assert plan.target_source != "missing"

    def test_swing_high_target_candidate(self):
        df = _df_with_swings()
        snap = _snap(price=100.0, resistance=0.0, pivot_r1=0.0, keltner_upper=0.0)
        cands = build_target_candidates(snap, "long", df, None, backtest_ok=False, price=100.0)
        assert any(c.method == "swing_high" for c in cands)

    def test_atr_fallback_labeled(self):
        snap = _snap(price=100.0, resistance=0.0, pivot_r1=0.0, keltner_upper=0.0, atr=3.0)
        cands = build_target_candidates(snap, "long", None, None, backtest_ok=False, price=100.0)
        atr_cands = [c for c in cands if c.method.startswith("atr_")]
        assert atr_cands
        assert all(c.source == "atr_fallback" for c in atr_cands)
        assert any("ATR fallback" in " ".join(c.warnings) for c in atr_cands)

    def test_analyst_target_not_used_as_system_target(self):
        record = {
            "ticker": "TEST",
            "trade_bias": "long",
            "data_status": "OK",
            "analyst_reports": {"fundamentals": {"analyst_price_target": 200.0}},
        }
        snap = _snap(price=100.0, resistance=0.0, pivot_r1=0.0, keltner_upper=0.0, atr=0.0, support=0.0)
        plan = build_deep_risk_plan(record, snap)
        assert plan.analyst_target == 200.0
        assert plan.target_price != 200.0 or plan.target_price is None

    def test_support_invalidation_selected(self):
        snap = _snap(support=96.0, ema_20=98.0)
        inv = build_invalidation_candidates(snap, "long", None, price=100.0)
        assert any(c.method == "support" for c in inv)
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "long", "data_status": "OK"}, snap)
        assert plan.invalidation_price is not None

    def test_ema_invalidation_candidate(self):
        snap = _snap(support=0.0, pivot_s1=0.0)
        inv = build_invalidation_candidates(snap, "long", None, price=100.0)
        assert any(c.method == "ema_20" for c in inv)

    def test_invalidation_wrong_side_rejected(self):
        snap = _snap(resistance=110.0)
        inv = build_invalidation_candidates(snap, "long", None, price=100.0)
        assert all(c.price < 100.0 for c in inv)

    def test_rr_computed_correctly(self):
        snap = _snap(resistance=112.0, support=96.0)
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "long", "data_status": "OK"}, snap)
        assert plan.estimated_rr is not None
        # Pair selection prefers best structural R/R (resistance + tighter ema_20 vs support)
        assert plan.estimated_rr >= round((112.0 - 100.0) / (100.0 - 96.0), 2)

    def test_pair_selection_improves_rr_over_nearest_target(self):
        snap = _snap(resistance=102.0, pivot_r1=105.0, support=85.0, ema_20=98.0, ema_50=95.0)
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "long", "data_status": "OK"}, snap)
        assert plan.estimated_rr is not None
        assert plan.estimated_rr >= 1.0
        assert plan.target_price == 105.0 or plan.target_price == 102.0

    def test_neutral_bias_watchlist_or_unavailable(self):
        snap = _snap(trend="neutral")
        bias, plan_type, _ = resolve_effective_bias({"trade_bias": "watch"}, snap)
        assert bias == "neutral"
        assert plan_type == "unavailable"
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "watch", "data_status": "OK"}, snap)
        assert plan.risk_plan_type in ("unavailable", "watchlist_only", "diagnostic_only")
        assert plan.risk_plan_type != "promotable"

    def test_apply_syncs_risk_label_to_analyst_reports(self):
        snap = _snap(resistance=112.0, support=96.0)
        plan = build_deep_risk_plan({"ticker": "TEST", "trade_bias": "long", "data_status": "OK"}, snap)
        record = {"ticker": "TEST", "analyst_reports": {"risk": {"risk_label": "BAD_RISK"}}}
        out = apply_deep_risk_plan_to_record(record, plan)
        assert out["risk_label"] == plan.risk_label
        assert out["analyst_reports"]["risk"]["risk_label"] == plan.risk_label

    def test_avoid_cannot_create_promotable_plan(self):
        snap = _snap()
        record = {
            "ticker": "TEST",
            "trade_bias": "long",
            "data_status": "OK",
            "research_classification": "Avoid / Poor Evidence",
        }
        plan = build_deep_risk_plan(record, snap)
        assert plan.risk_plan_type == "diagnostic_only"
        rec = apply_deep_risk_plan_to_record(dict(record), plan)
        assert rec["trade_allowed"] is False

    def test_no_buy_sell_language_in_module(self):
        import src.research.risk_plan_engine as mod

        source = open(mod.__file__, encoding="utf-8").read().lower()
        for word in (" buy ", " sell ", "place_order", "execute_trade"):
            assert word not in source
