"""Phase 12.5 — price source verification and debug tests."""

import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data_fetchers.price_verification import (
    PRICE_SOURCE_ADJUSTED_CLOSE,
    format_price_debug,
    normalize_trading_ohlcv,
    resolve_current_price,
)
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.processors.indicators import IndicatorEngine
from src.processors.price_sanity import validate_ticker_price, PRICE_SOURCE


def _trading_df(close: float = 100.0, *, include_adj: bool = False) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=60, freq="D")
    c = np.full(60, close, dtype=float)
    data = {
        "Open": c * 0.99,
        "High": c * 1.01,
        "Low": c * 0.98,
        "Close": c,
        "Volume": np.full(60, 1_000_000.0),
    }
    if include_adj:
        data["Adj Close"] = c * 0.5  # intentional mismatch for tests
    df = pd.DataFrame(data, index=dates)
    return normalize_trading_ohlcv(df, auto_adjust=True)


def _snap(price: float, ticker: str = "SOXL"):
    engine = IndicatorEngine()
    df = _trading_df(price)
    return engine.calculate(df, ticker, "1D")


class TestPriceVerification:
    def test_current_price_matches_latest_close(self):
        df = _trading_df(228.5)
        price, source = resolve_current_price(df)
        snap = _snap(price)
        assert price == pytest.approx(228.5)
        assert snap.price == pytest.approx(228.5)
        assert source == PRICE_SOURCE_ADJUSTED_CLOSE

    def test_price_not_multiplied_or_scaled(self):
        df = _trading_df(50.0)
        snap = _snap(50.0)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "OK"
        assert gate.current_price == pytest.approx(gate.latest_close)

    def test_price_source_present_on_gate_and_record_fields(self):
        df = _trading_df(42.0)
        snap = _snap(42.0)
        gate = validate_ticker_price(df, snap, ticker="AMD")
        assert gate.price_source == PRICE_SOURCE
        assert gate.ohlcv_adjustment_policy is not None

    def test_obvious_mismatch_triggers_bad_data(self):
        df = _trading_df(100.0)
        snap = _snap(120.0)
        gate = validate_ticker_price(df, snap, ticker="SPY")
        assert gate.status == "BAD_DATA"

    def test_mixed_close_adj_close_triggers_bad_data(self):
        df = _trading_df(100.0, include_adj=True)
        # Force Adj Close back in after normalize dropped it — simulate mixed frame
        df["Adj Close"] = 50.0
        snap = _snap(100.0)
        gate = validate_ticker_price(df, snap, ticker="MU")
        assert gate.status == "BAD_DATA"
        assert any("mixed adjustment" in w for w in gate.warnings)

    def test_suspicious_scaling_triggers_bad_data(self):
        df = _trading_df(100.0)
        snap = _snap(1000.0)
        gate = validate_ticker_price(df, snap, ticker="SOXL")
        assert gate.status == "BAD_DATA"
        assert any("scaling" in w for w in gate.warnings)

    def test_debug_output_includes_price_source(self):
        snap = YahooDataFetcher().get_price_debug("SOXL")
        # Offline/sandbox may have empty data — still verify formatter + keys
        text = format_price_debug(snap)
        assert "PRICE DEBUG — SOXL" in text
        assert "price_source:" in text
        assert "Latest Close:" in text
        assert snap.price_source is not None

    def test_debug_output_amd_spy_qqq(self):
        fetcher = YahooDataFetcher()
        for ticker in ("AMD", "SPY", "QQQ"):
            text = format_price_debug(fetcher.get_price_debug(ticker))
            assert f"PRICE DEBUG — {ticker}" in text
            assert "price_source:" in text

    def test_normalize_drops_redundant_adj_close(self):
        dates = pd.date_range(end=datetime.now(), periods=5, freq="D")
        raw = pd.DataFrame(
            {
                "Open": [10, 10, 10, 10, 10],
                "High": [11, 11, 11, 11, 11],
                "Low": [9, 9, 9, 9, 9],
                "Close": [10, 10, 10, 10, 10],
                "Adj Close": [10, 10, 10, 10, 10],
                "Volume": [100, 100, 100, 100, 100],
            },
            index=dates,
        )
        norm = normalize_trading_ohlcv(raw, auto_adjust=True)
        assert "Adj Close" not in norm.columns
        assert norm.attrs["ohlcv_adjustment"] == "yfinance_auto_adjust_true"

    def test_quote_mismatch_warning_not_bad_data(self):
        df = _trading_df(100.0)
        snap = _snap(100.0)
        gate = validate_ticker_price(
            df,
            snap,
            ticker="QQQ",
            quote_price=106.0,
            quote_source="yahoo_fast_info_last_price",
        )
        assert gate.status == "WARNING"
        assert gate.regular_market_price == pytest.approx(106.0)
