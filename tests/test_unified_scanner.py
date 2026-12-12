"""
Tests for Phase 4 unified scanner consolidation.
"""

import os
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.scanners.universe import (
    UNIVERSE_CHOICES,
    get_universe_config,
    instrument_count,
    iter_instruments,
    resolve_universe,
)
from src.scanners.unified_scanner import UnifiedScanner, get_scanner
from src.etf_scanner import ETFScanner
from src.tradovate_scanner import TradovateScanner
from src.ninjatrader_scanner import NinjaTraderScanner


class TestUniverse:
    def test_choices(self):
        assert "etfs" in UNIVERSE_CHOICES
        assert "ninjatrader" in UNIVERSE_CHOICES

    def test_futures_alias(self):
        assert resolve_universe("futures") == "tradovate"

    def test_instrument_counts(self):
        assert instrument_count("etfs") >= 5
        assert instrument_count("tradovate") >= 10
        assert instrument_count("ninjatrader") >= instrument_count("tradovate")

    def test_etf_instruments(self):
        symbols = [i.yahoo_symbol for i in iter_instruments("etfs")]
        assert "SPY" in symbols
        assert "SMH" in symbols


class TestUnifiedScanner:
    def _mock_daily_df(self):
        import numpy as np
        from datetime import datetime

        n = 60
        dates = pd.date_range(end=datetime.now(), periods=n, freq="D")
        close = 100 + np.cumsum(np.random.randn(n) * 0.5)
        return pd.DataFrame(
            {
                "Open": close,
                "High": close + 1,
                "Low": close - 1,
                "Close": close,
                "Volume": np.random.randint(1_000_000, 5_000_000, n),
            },
            index=dates,
        )

    def test_get_scanner_factory(self):
        scanner = get_scanner("etfs")
        assert isinstance(scanner, UnifiedScanner)
        assert scanner.config.key == "etfs"

    def test_analyze_returns_none_on_empty_data(self):
        scanner = UnifiedScanner(universe="etfs")
        from src.scanners.universe import Instrument

        with patch.object(scanner.fetcher, "get_data", return_value=pd.DataFrame()):
            result = scanner.analyze_instrument(
                Instrument("FAKE", "FAKE", "Fake")
            )
        assert result is None

    def test_analyze_returns_dict_with_mock_data(self):
        scanner = UnifiedScanner(universe="etfs")
        from src.scanners.universe import Instrument

        df = self._mock_daily_df()
        with patch.object(scanner.fetcher, "get_data", return_value=df):
            result = scanner.analyze_instrument(
                Instrument("TEST", "TEST", "Test ETF")
            )
        # May be None if not actionable — either way should not raise
        assert result is None or "symbol" in result


class TestBackwardCompatWrappers:
    def test_etf_scanner_delegates(self):
        s = ETFScanner()
        assert isinstance(s._scanner, UnifiedScanner)

    def test_tradovate_scanner_delegates(self):
        s = TradovateScanner()
        assert s._scanner.universe_key == "tradovate"

    def test_ninjatrader_import_and_delegates(self):
        s = NinjaTraderScanner()
        assert s._scanner.universe_key == "ninjatrader"

    def test_ninjatrader_universe_size(self):
        from configs.settings import NINJATRADER_FUTURES

        assert len(list(iter_instruments("ninjatrader"))) == len(NINJATRADER_FUTURES)
