"""
Tests for the Phase 2 rules-based grader (strategy/rules.md).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.processors.indicators import IndicatorSnapshot
from src.scoring.rules_grader import RulesGrader, get_rules_grader
from src.scoring.phase_classifier import (
    classify_market_phase,
    normalize_primary_trend,
    phase_aligns_with_trend,
)


def _snapshot(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SOXL",
        timeframe="1D",
        price=50.0,
        ema_20=48.0,
        ema_50=45.0,
        ema_200=40.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=49.0,
        atr=2.0,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=47.0,
        fib_50=48.0,
        fib_61_8=49.0,
        pivot_s1=48.0,
        pivot_r1=52.0,
        keltner_upper=53.0,
        keltner_lower=47.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=47.5,
        resistance=52.0,
        date="2026-05-31",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


class TestPhaseClassifier:
    def test_normalize_bullish_trend(self):
        ind = _snapshot(trend="strong_bullish")
        assert normalize_primary_trend(ind) == "bullish"

    def test_classify_public_participation(self):
        ind = _snapshot(trend="strong_bullish", volume_regime="high", rsi=60, obv_trend="rising")
        phase = classify_market_phase(ind, "bullish")
        assert phase == "public_participation"

    def test_phase_alignment_bullish(self):
        assert phase_aligns_with_trend("bullish", "public_participation")
        assert not phase_aligns_with_trend("bullish", "panic_continuation")


class TestRulesGrader:
    def test_factory(self):
        assert isinstance(get_rules_grader(), RulesGrader)

    def test_grade_a_full_alignment(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot())
        assert result.setup_grade == "A"
        assert result.primary_trend == "bullish"
        assert result.market_phase == "public_participation"
        assert result.bias == "long"
        assert result.volume_confirmation == "yes"
        assert result.max_loss_defined is True
        assert result.invalidation_level is not None
        assert result.data_confidence_score > 0.4
        assert "Grade A" in " ".join(result.reasons)

    def test_grade_b_missing_volume_only(self):
        grader = RulesGrader()
        result = grader.grade(
            _snapshot(volume_regime="normal", obv_trend="flat")
        )
        assert result.setup_grade == "B"
        assert result.volume_confirmation == "unclear"

    def test_grade_c_weak_setup(self):
        grader = RulesGrader()
        result = grader.grade(
            _snapshot(
                trend="bullish",
                trend_strength=0.55,
                volume_regime="normal",
                obv_trend="flat",
                price=46.0,
                ema_20=48.0,
                rsi=48,
            )
        )
        assert result.setup_grade in ("B", "C", "No Trade")

    def test_no_trade_insufficient_data(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot(price=0, date="N/A"))
        assert result.setup_grade == "No Trade"
        assert result.max_loss_defined is False
        assert "Insufficient market data" in result.reasons[0]

    def test_no_trade_price_action_conflicts_with_trend(self):
        grader = RulesGrader()
        result = grader.grade(
            _snapshot(
                trend="strong_bullish",
                price=44.0,
                support=45.0,
                rsi_divergence="none",
            )
        )
        assert result.setup_grade == "No Trade"
        assert result.price_action_confirmed is False
        assert any("conflicts" in r.lower() for r in result.reasons)

    def test_bearish_short_grade(self):
        grader = RulesGrader()
        result = grader.grade(
            _snapshot(
                trend="strong_bearish",
                trend_strength=0.8,
                price=45.0,
                ema_20=48.0,
                ema_50=50.0,
                ema_200=52.0,
                rsi=32,
                obv_trend="falling",
                volume_regime="high",
                support=44.0,
                resistance=48.0,
            )
        )
        assert result.primary_trend == "bearish"
        assert result.bias in ("short", "watch", "neutral")
        assert result.market_phase in ("panic_continuation", "distribution", "discouragement")

    def test_output_fields_present(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot())
        d = result.to_dict()
        for key in (
            "ticker",
            "primary_trend",
            "market_phase",
            "bias",
            "setup_grade",
            "reasons",
            "invalidation_level",
            "max_loss_defined",
            "volume_confirmation",
            "risk_warning",
            "data_confidence_score",
        ):
            assert key in d

    def test_reversal_allows_counter_trend_consideration(self):
        grader = RulesGrader()
        result = grader.grade(
            _snapshot(
                trend="strong_bearish",
                rsi_divergence="bullish",
                price=50.0,
                ema_20=48.0,
                volume_regime="high",
                obv_trend="rising",
            )
        )
        assert result.reversal_setup is True

    def test_low_volume_capped_at_c(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot(volume_regime="low", obv_trend="flat"))
        assert result.volume_confirmation == "no"
        assert result.setup_grade == "C"
        assert "low volume" in " ".join(result.reasons).lower()

    def test_low_volume_no_trade_or_capped(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot(volume_regime="low", obv_trend="flat"))
        assert result.volume_confirmation == "no"
        assert result.setup_grade in ("C", "No Trade")

    def test_invalidation_far_from_price_warns_in_grader_not_data(self):
        """Rules grader warns on far invalidation; data gate stays independent."""
        grader = RulesGrader()
        snap = _snapshot(
            price=100.0,
            support=50.0,
            atr=1.0,
            volume_regime="high",
            obv_trend="rising",
        )
        result = grader.grade(snap)
        assert "far from price" in result.risk_warning.lower() or "verify structure" in result.risk_warning.lower()

        from src.processors.price_sanity import validate_ticker_price
        import numpy as np
        import pandas as pd
        from datetime import datetime

        closes = [100.0] * 60
        dates = pd.date_range(end=datetime.now(), periods=60, freq="D")
        df = pd.DataFrame(
            {"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 1e6},
            index=dates,
        )
        gate = validate_ticker_price(df, snap)
        assert gate.status == "OK"

    def test_data_confidence_reflects_missing_sentiment_note(self):
        grader = RulesGrader()
        result = grader.grade(_snapshot(), sentiment_data=None, data_status={"market_data": "available"})
        assert result.data_confidence_score > 0
        assert "partial" in result.risk_warning.lower() or "catalyst" in result.risk_warning.lower()

    def test_legacy_scorer_still_importable(self):
        from src.scoring import get_legacy_scorer

        legacy = get_legacy_scorer()
        assert legacy.__class__.__name__ == "SOXLSetupScorer"
