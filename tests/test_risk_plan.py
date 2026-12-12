"""Phase 10 — paper risk plan and trade_allowed gate tests."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.processors.indicators import IndicatorSnapshot
from src.processors.price_sanity import PriceGateResult, apply_price_gate_to_record
from src.processors.risk_plan import compute_risk_plan, apply_risk_plan_to_record
from src.scoring.rules_grader import RulesGrader
from src.journal.records import build_ticker_record


def _snapshot(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SOXL",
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
        resistance=105.0,
        date="2026-06-01",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


def _gate_ok(**overrides) -> PriceGateResult:
    gate = PriceGateResult(
        status="OK",
        latest_close=100.0,
        current_price=100.0,
    )
    for k, v in overrides.items():
        setattr(gate, k, v)
    return gate


class TestRiskPlan:
    def test_a_setup_ok_data_trade_allowed(self):
        snap = _snapshot(resistance=112.0, pivot_r1=108.0, keltner_upper=103.0)
        rules = RulesGrader().grade(snap)
        assert rules.setup_grade == "A"

        plan = compute_risk_plan(
            rules,
            snap,
            setup_label=rules.setup_grade,
            trade_bias=rules.bias,
            data_status="OK",
            account_size=1000,
        )
        assert plan.complete is True
        assert plan.max_dollar_risk == 10.0
        assert plan.suggested_position_value > 0
        assert plan.suggested_shares > 0
        assert plan.risk_reward_ratio >= 1.5
        assert plan.trade_allowed is True
        assert plan.block_reasons == []

    def test_bad_data_blocks_trade(self):
        rules = RulesGrader().grade(_snapshot())
        record = build_ticker_record(
            rules,
            _snapshot(),
            price_gate=PriceGateResult(status="BAD_DATA", warnings=["no data"]),
        )
        assert record["trade_allowed"] is False
        assert record["trade_allowed_label"] == "NO"
        assert "data_status" in record["trade_block_reason"]
        assert record["risk_plan"]["trade_allowed"] is False

    def test_c_grade_blocks_trade(self):
        rules = RulesGrader().grade(
            _snapshot(volume_regime="low", obv_trend="flat")
        )
        assert rules.setup_grade == "C"
        plan = compute_risk_plan(
            rules,
            _snapshot(volume_regime="low", obv_trend="flat"),
            setup_label=rules.setup_grade,
            trade_bias="watch",
            data_status="OK",
            invalidation_distance_pct=5.0,
        )
        assert plan.trade_allowed is False
        assert any("not A or B" in r for r in plan.block_reasons)

    def test_invalidation_too_far_blocks_trade_risk_not_data(self):
        rules = RulesGrader().grade(_snapshot())
        plan = compute_risk_plan(
            rules,
            _snapshot(),
            setup_label="A",
            trade_bias="long",
            data_status="OK",
            invalidation_distance_pct=20.0,
        )
        assert plan.trade_allowed is False
        assert plan.risk_status == "BAD_RISK"
        assert any("invalidation distance too far" in b for b in plan.block_reasons)

    def test_missing_invalidation_blocks_trade(self):
        snap = _snapshot(
            price=100.0,
            support=0.0,
            atr=0.0,
            vwap=0.0,
            ema_20=0.0,
            ema_50=0.0,
            keltner_lower=0.0,
        )
        rules = RulesGrader().grade(snap)
        rules.invalidation_level = None
        rules.max_loss_defined = False
        rules.max_loss_per_share = None
        plan = compute_risk_plan(
            rules,
            snap,
            setup_label="A",
            trade_bias="long",
            data_status="OK",
            invalidation_distance_pct=None,
        )
        assert plan.trade_allowed is False
        assert any("invalidation" in r or "max loss" in r for r in plan.block_reasons)

    def test_rr_too_low_blocks_trade(self):
        rules = RulesGrader().grade(_snapshot(price=100.0, resistance=101.0, atr=10.0))
        plan = compute_risk_plan(
            rules,
            _snapshot(price=100.0, resistance=101.0, atr=10.0),
            setup_label="A",
            trade_bias="long",
            data_status="OK",
            invalidation_distance_pct=5.0,
        )
        assert plan.risk_reward_ratio is not None
        assert plan.risk_reward_ratio < 1.5
        assert plan.trade_allowed is False
        assert any("R/R" in r for r in plan.block_reasons)

    def test_risk_plan_json_fields(self):
        rules = RulesGrader().grade(_snapshot())
        gate = _gate_ok()
        record = {"setup_label": "A", "trade_bias": "long", "risk_plan": {}}
        apply_price_gate_to_record(record, gate)
        plan = compute_risk_plan(
            rules,
            _snapshot(),
            setup_label="A",
            trade_bias="long",
            data_status="OK",
            invalidation_distance_pct=5.0,
        )
        apply_risk_plan_to_record(record, plan)
        rp = record["risk_plan"]
        assert rp["complete"] is True
        assert "max_dollar_risk" in rp
        assert "position_value" in rp
        assert "trade_allowed" in rp
        assert "block_reasons" in rp
        assert rp["research_only"] is True

    def test_build_ticker_record_includes_risk_plan(self):
        snap = _snapshot(resistance=112.0, pivot_r1=108.0, keltner_upper=103.0)
        rules = RulesGrader().grade(snap)
        record = build_ticker_record(
            rules, snap, price_gate=_gate_ok()
        )
        assert record["risk_plan"]["complete"] is True
        assert record["risk_status"] == "OK"
        assert record["trade_allowed"] is True

    def test_no_broker_execution_surface(self):
        """Risk plan module must not import order execution APIs."""
        import src.processors.risk_plan as mod

        source = open(mod.__file__, encoding="utf-8").read().lower()
        for forbidden in ("place_order", "execute_trade", "alpaca", "ibkr", "submit_order"):
            assert forbidden not in source
