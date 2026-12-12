"""Phase 9 — price and invalidation sanity gate tests."""

import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.processors.indicators import IndicatorSnapshot, IndicatorEngine
from src.processors.price_sanity import (
    PriceGateResult,
    validate_ticker_price,
    invalidation_distance_pct,
    apply_price_gate_to_record,
    CLOSE_MATCH_BAD_PCT,
    PRICE_SOURCE,
)
from src.data_fetchers.price_verification import normalize_trading_ohlcv
from src.scoring.rules_grader import RulesGrader
from src.journal.records import build_ticker_record


def _synthetic_ohlcv(days: int = 60) -> pd.DataFrame:
    np.random.seed(7)
    dates = pd.date_range(end=pd.Timestamp.now(), periods=days, freq="D")
    close = 100 + np.cumsum(np.random.randn(days) * 0.8)
    return pd.DataFrame(
        {
            "Open": close + np.random.randn(days) * 0.3,
            "High": close + 1.5,
            "Low": close - 1.5,
            "Close": close,
            "Volume": np.random.randint(1_000_000, 5_000_000, size=days),
        },
        index=dates,
    )


class TestPriceSanity:
    def test_normal_realistic_price_ok(self):
        closes = [45 + i * 0.2 for i in range(60)]
        df = _synthetic_ohlcv_from_closes(closes)
        snap = _snapshot(price=float(closes[-1]))
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"
        assert gate.current_price == gate.latest_close
        assert gate.price_source == PRICE_SOURCE

    def test_missing_current_price_bad_data(self):
        df = _ohlcv_flat(50.0)
        snap = _snapshot(price=0, date="N/A")
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "BAD_DATA"

    def test_price_far_from_latest_close_warning(self):
        df = _ohlcv_flat(50.0)
        snap = _snapshot(price=50.4)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "WARNING"

    def test_price_very_far_from_close_bad_data(self):
        df = _ohlcv_flat(50.0)
        snap = _snapshot(price=50.0 * (1 + CLOSE_MATCH_BAD_PCT / 100 + 0.02))
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "BAD_DATA"

    def test_empty_ohlcv_bad_data(self):
        snap = _snapshot()
        gate = validate_ticker_price(pd.DataFrame(), snap, ticker="SOXS")
        assert gate.status == "BAD_DATA"

    def test_invalidation_distance_helper(self):
        assert invalidation_distance_pct(100.0, 85.0) == 15.0

    def test_far_invalidation_does_not_change_data_gate(self):
        df = _ohlcv_flat(100.0)
        snap = _snapshot(price=100.0, support=50.0)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"
        assert invalidation_distance_pct(100.0, 50.0) == 50.0

    def test_bad_data_blocks_ab_trade_signal(self):
        rules = RulesGrader().grade(_snapshot())
        assert rules.setup_grade == "A"

        gate = validate_ticker_price(pd.DataFrame(), _snapshot(), ticker="SOXL")
        assert gate.status == "BAD_DATA"

        record = build_ticker_record(
            rules, _snapshot(), legacy_grade="A+", price_gate=gate
        )
        assert record["setup_label"] == "No Trade"
        assert record["data_status"] == "BAD_DATA"
        assert record["risk_status"] == "BAD_RISK"
        assert record["trade_allowed"] is False

    def test_indicator_engine_price_matches_latest_close(self):
        closes = [40 + i * 0.3 for i in range(80)]
        df = _synthetic_ohlcv_from_closes(closes)
        snap = IndicatorEngine().calculate(df, "SOXL", "1D")
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"
        assert gate.close_price_delta_pct == 0.0

    def test_apply_price_gate_record_fields(self):
        record = {"setup_label": "B", "decision": "paper_trade", "trade_bias": "long", "reason": "test"}
        gate = validate_ticker_price(_ohlcv_flat(50.0), _snapshot(price=50.0), ticker="SOXS")
        apply_price_gate_to_record(record, gate)
        assert record["data_status"] == "OK"
        assert record["latest_close"] == 50.0
        assert record["current_price"] == 50.0


def _ohlcv_flat(price: float, n: int = 60) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=n, freq="D")
    close = np.full(n, price, dtype=float)
    df = pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1e6},
        index=dates,
    )
    return normalize_trading_ohlcv(df, auto_adjust=True)


def _synthetic_ohlcv_from_closes(closes) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=len(closes), freq="D")
    close = np.array(closes, dtype=float)
    df = pd.DataFrame(
        {
            "Open": close + np.random.randn(len(close)) * 0.3,
            "High": close + 1.5,
            "Low": close - 1.5,
            "Close": close,
            "Volume": np.random.randint(1_000_000, 5_000_000, size=len(close)),
        },
        index=dates,
    )
    return normalize_trading_ohlcv(df, auto_adjust=True)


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
