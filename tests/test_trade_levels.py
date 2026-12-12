"""Phase 11 — structure-based invalidation and target selection."""

import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch
from src.processors.price_sanity import PriceGateResult
from src.processors.risk_plan import compute_risk_plan
from src.processors.trade_levels import select_invalidation, select_target, select_trade_levels
from src.scoring.rules_grader import RulesGrader
from src.journal.records import build_ticker_record


def _ohlcv(closes, *, highs=None, lows=None) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=len(closes), freq="D")
    close = np.array(closes, dtype=float)
    high = np.array(highs, dtype=float) if highs is not None else close * 1.01
    low = np.array(lows, dtype=float) if lows is not None else close * 0.99
    return pd.DataFrame(
        {"Open": close * 0.995, "High": high, "Low": low, "Close": close, "Volume": 1_000_000},
        index=dates,
    )


def _snap(**overrides) -> IndicatorSnapshot:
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


class TestTradeLevels:
    def test_long_uses_support_when_no_swing(self):
        df = _ohlcv([100.0] * 40)
        snap = _snap(price=100.0, support=96.0)
        level, source, _ = select_invalidation(snap, "long", df)
        assert source == "support"
        assert level == 96.0

    def test_long_prefers_swing_low_over_support(self):
        closes = [100.0] * 35 + [99.0, 98.5, 99.5, 100.0]
        lows = [100.0] * 35 + [99.0, 97.5, 99.0, 100.0]
        highs = [c * 1.01 for c in closes]
        df = _ohlcv(closes, highs=highs, lows=lows)
        snap = _snap(price=100.0, support=95.0)
        level, source, _ = select_invalidation(snap, "long", df)
        assert source == "swing_low"
        assert level == pytest.approx(97.5)

    def test_short_uses_resistance_above_price(self):
        df = _ohlcv([100.0] * 40)
        snap = _snap(price=100.0, resistance=104.0, support=90.0)
        level, source, _ = select_invalidation(snap, "short", df)
        assert source == "resistance"
        assert level == 104.0

    def test_target_uses_nearest_resistance_before_atr(self):
        df = _ohlcv([100.0] * 40)
        snap = _snap(price=100.0, resistance=103.0, pivot_r1=108.0, atr=5.0)
        target, source = select_target(snap, "long", df)
        assert source == "resistance"
        assert target == 103.0

    def test_target_uses_nearest_support_before_atr_for_short(self):
        df = _ohlcv([100.0] * 40)
        snap = _snap(price=100.0, support=97.0, pivot_s1=92.0, atr=5.0)
        target, source = select_target(snap, "short", df)
        assert source == "support"
        assert target == 97.0

    def test_target_measured_move_before_atr_when_no_structure(self):
        snap = _snap(
            price=100.0,
            resistance=99.0,
            pivot_r1=99.0,
            keltner_upper=99.0,
            atr=5.0,
        )
        patterns = [
            PatternMatch(
                pattern="Bull Flag",
                direction="bullish",
                confidence=0.8,
                risk_reward=2.0,
                entry_price=100.0,
                stop_loss=96.0,
                target_price=110.0,
                description="test",
            )
        ]
        target, source = select_target(snap, "long", patterns=patterns)
        assert source.startswith("measured_move")
        assert target == 110.0

    def test_missing_target_blocks_trade(self):
        snap = _snap(
            price=100.0,
            resistance=99.0,
            pivot_r1=99.0,
            keltner_upper=99.0,
            atr=0.0,
        )
        rules = RulesGrader().grade(snap)
        plan = compute_risk_plan(
            rules,
            snap,
            setup_label="A",
            trade_bias="long",
            data_status="OK",
        )
        assert plan.target_price is None
        assert plan.trade_allowed is False
        assert any("target price missing" in b for b in plan.block_reasons)

    def test_wide_invalidation_bad_risk_not_bad_data(self):
        snap = _snap(price=100.0, support=50.0, resistance=105.0, atr=2.0)
        df = _ohlcv([100.0] * 40)
        rules = RulesGrader().grade(snap)
        record = build_ticker_record(rules, snap, price_gate=PriceGateResult(status="OK"), df=df)
        assert record["data_status"] == "OK"
        assert record["risk_status"] == "BAD_RISK"
        assert record["trade_allowed"] is False
        assert record["invalidation_quality"] == "WIDE"
        assert "invalidation distance too far" in record["trade_block_reason"]

    def test_valid_ab_ok_data_good_rr_trade_allowed_yes(self):
        snap = _snap(price=100.0, support=97.0, resistance=112.0, atr=1.5)
        df = _ohlcv([100.0] * 40)
        rules = RulesGrader().grade(snap)
        assert rules.setup_grade == "A"
        record = build_ticker_record(
            rules,
            snap,
            price_gate=PriceGateResult(status="OK", latest_close=100.0, current_price=100.0),
            df=df,
        )
        assert record["data_status"] == "OK"
        assert record["risk_status"] == "OK"
        assert record["trade_allowed"] is True
        assert record["rr_quality"] == "GOOD"
        assert record["invalidation_quality"] == "GOOD"
        assert record["target_quality"] == "GOOD"

    def test_quality_labels_on_level_selection(self):
        snap = _snap(price=100.0, support=97.0, resistance=112.0, pivot_r1=115.0)
        levels = select_trade_levels(snap, "long", df=_ohlcv([100.0] * 40))
        assert levels.invalidation_quality == "GOOD"
        assert levels.target_quality == "GOOD"
        assert levels.rr_quality == "GOOD"
        assert levels.invalidation_source == "support"
        assert levels.target_source == "resistance"
