"""Phase 10.5 — separate data quality from risk quality."""

import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.processors.indicators import IndicatorSnapshot
from src.processors.price_sanity import (
    validate_ticker_price,
    apply_price_gate_to_record,
    CLOSE_MATCH_BAD_PCT,
)
from src.processors.risk_plan import compute_risk_plan
from src.scoring.rules_grader import RulesGrader
from src.journal.records import build_ticker_record


def _ohlcv(closes, **kwargs) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=len(closes), freq="D")
    close = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": close * 0.995,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": kwargs.get("volume", 1_000_000),
        },
        index=dates,
    )


def _snap(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SPY",
        timeframe="1D",
        price=500.0,
        ema_20=498.0,
        ema_50=495.0,
        ema_200=480.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=499.0,
        atr=5.0,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=497.0,
        fib_50=498.0,
        fib_61_8=499.0,
        pivot_s1=497.0,
        pivot_r1=505.0,
        keltner_upper=503.0,
        keltner_lower=497.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=475.0,
        resistance=502.0,
        date="2026-06-01",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


class TestDataRiskSeparation:
    def test_spy_5pct_invalidation_data_ok_risk_bad_trade_no(self):
        """5% stop with tight target -> BAD_RISK via R/R, not BAD_DATA."""
        snap = _snap(ticker="SPY", price=500.0, support=475.0, resistance=502.0, atr=5.0)
        df = _ohlcv([500.0] * 60)
        gate = validate_ticker_price(df, snap, ticker="SPY")
        assert gate.status == "OK"

        rules = RulesGrader().grade(snap)
        plan = compute_risk_plan(
            rules,
            snap,
            setup_label=rules.setup_grade,
            trade_bias=rules.bias,
            data_status="OK",
        )
        assert plan.invalidation_distance_pct is not None
        assert plan.invalidation_distance_pct <= 15.0
        assert plan.risk_status == "BAD_RISK"
        assert plan.trade_allowed is False
        assert any("R/R" in b for b in plan.block_reasons)

    def test_soxl_45pct_invalidation_data_ok_risk_bad(self):
        snap = _snap(ticker="SOXL", price=100.0, support=50.0, resistance=105.0, atr=2.0)
        df = _ohlcv([100.0] * 60)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"

        rules = RulesGrader().grade(snap)
        plan = compute_risk_plan(
            rules,
            snap,
            setup_label="A",
            trade_bias="long",
            data_status="OK",
            df=df,
        )
        assert plan.invalidation_distance_pct is not None
        assert plan.invalidation_distance_pct > 15.0
        assert plan.risk_status == "BAD_RISK"
        assert plan.trade_allowed is False
        assert any("invalidation distance too far" in b for b in plan.block_reasons)

    def test_missing_ohlcv_bad_data(self):
        snap = _snap()
        gate = validate_ticker_price(pd.DataFrame(), snap)
        assert gate.status == "BAD_DATA"

    def test_price_far_from_close_bad_data(self):
        df = _ohlcv([100.0] * 60)
        snap = _snap(price=100.0 * (1 + CLOSE_MATCH_BAD_PCT / 100 + 0.01))
        gate = validate_ticker_price(df, snap)
        assert gate.status == "BAD_DATA"

    def test_price_slightly_off_close_warning_not_bad_data(self):
        df = _ohlcv([100.0] * 60)
        snap = _snap(ticker="SOXL", price=100.6)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "WARNING"

    def test_b_grade_ok_data_far_invalidation_trade_no_for_risk(self):
        from tests.test_rules_grader import _snapshot as rules_snap

        snap = rules_snap(
            ticker="SOXL",
            price=100.0,
            support=50.0,
            resistance=112.0,
            volume_regime="normal",
            obv_trend="flat",
        )
        df = _ohlcv([100.0] * 60)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"

        rules = RulesGrader().grade(snap)
        assert rules.setup_grade == "B"

        record = build_ticker_record(rules, snap, price_gate=gate)
        assert record["data_status"] == "OK"
        assert record["risk_status"] == "BAD_RISK"
        assert record["trade_allowed"] is False
        assert "invalidation distance too far" in record["trade_block_reason"]

    def test_far_invalidation_does_not_mark_bad_data_on_record(self):
        snap = _snap(ticker="SOXL", price=100.0, support=50.0, resistance=105.0)
        df = _ohlcv([100.0] * 60)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        rules = RulesGrader().grade(snap)

        record = {"setup_label": rules.setup_grade, "trade_bias": rules.bias, "reason": "test", "decision": "paper_trade"}
        apply_price_gate_to_record(record, gate)
        assert record["data_status"] == "OK"

        plan = compute_risk_plan(
            rules,
            snap,
            setup_label=record["setup_label"],
            trade_bias=record["trade_bias"],
            data_status=record["data_status"],
        )
        assert plan.risk_status == "BAD_RISK"

    def test_record_has_risk_status_and_block_reasons(self):
        snap = _snap(resistance=560.0)
        rules = RulesGrader().grade(snap)
        df = _ohlcv([500.0] * 60)
        gate = validate_ticker_price(df, snap)
        record = build_ticker_record(rules, snap, price_gate=gate)
        assert "risk_status" in record
        assert "block_reasons" in record
        assert "trade_allowed" in record
