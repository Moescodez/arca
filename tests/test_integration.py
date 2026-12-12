"""
SOXL Ultimate Prediction Engine — Integration Tests
Tests data fetchers (mocked), backtest pipeline, alerts, and model save/load.
Run with: python -m pytest tests/
"""

import os
import sys
import json
import tempfile
import pickle
from datetime import datetime, timedelta
from unittest.mock import Mock, patch, MagicMock

import numpy as np
import pandas as pd
import pytest

# Ensure repo root on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data_fetchers.polygon_fetcher import PolygonDataFetcher
from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher
from src.data_fetchers.news_fetcher import NewsDataFetcher
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.backtest.engine import BacktestEngine, PortfolioBacktester
from src.processors.indicators import IndicatorEngine
from src.processors.setup_scorer import SOXLSetupScorer
from src.ml.predictor import MLPredictor


def test_continuous_improvement_research_contracts():
    from src.ai.research_evals import run_contract_evals

    report = run_contract_evals(persist=False)
    assert report["status"] == "pass"
    assert report["passed_count"] == report["case_count"]
    assert report["paid_calls"] == 0


def test_backtest_execution_gap_integrity():
    from src.backtest.execution import simulate_bracket

    frame = pd.DataFrame({"Open": [100, 80], "High": [101, 85], "Low": [99, 75],
                          "Close": [100, 82], "Volume": [100, 100]}, index=pd.date_range("2024-01-01", periods=2))
    result = simulate_bracket(frame, 0, "bullish", 100, 90, 130, cost_bps=0)
    assert result["exit_price"] == 80 and result["rr_realized"] == -2


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════

def _make_synthetic_ohlcv(days: int = 30, seed: int = 42) -> pd.DataFrame:
    """Generate synthetic OHLCV data for testing."""
    np.random.seed(seed)
    base = 100.0
    dates = pd.date_range(end=datetime.now(), periods=days, freq="D")
    close = base + np.cumsum(np.random.randn(days) * 1.5)
    open_p = close + np.random.randn(days) * 0.5
    high = np.maximum(open_p, close) + np.random.rand(days) * 2
    low = np.minimum(open_p, close) - np.random.rand(days) * 2
    volume = np.random.randint(1_000_000, 10_000_000, size=days)
    df = pd.DataFrame({
        "Open": open_p,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": volume,
    }, index=dates)
    return df


def _make_mock_response(status_code: int, json_data: dict) -> Mock:
    """Create a mock requests Response object."""
    resp = Mock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.raise_for_status = Mock()
    return resp


# ═══════════════════════════════════════════════════════════════════
# Data Fetcher Tests
# ═══════════════════════════════════════════════════════════════════

class TestPolygonDataFetcher:
    def test_get_realtime_quote_success(self):
        with patch.object(PolygonDataFetcher, "_probe_auth_once"):
            fetcher = PolygonDataFetcher(api_key="fixture-key")
        mock_data = {
            "ticker": {
                "day": {"c": 150.0, "v": 1000000},
                "prevDay": {"v": 900000},
                "lastQuote": {"p": 149.9, "P": 150.1},
                "lastTrade": {"p": 150.0, "t": 1234567890000},
            }
        }
        with patch.object(fetcher, "_request", return_value=mock_data):
            result = fetcher.get_realtime_quote("AAPL")
        assert result["last"] == 150.0
        assert result["source"] == "polygon"

    def test_get_realtime_quote_fallback_no_key(self):
        """If API key missing, should fall back to Yahoo live quote (F1: yahoo_quote_fallback)."""
        with patch.dict(os.environ, {"POLYGON_API_KEY": ""}):
            fetcher = PolygonDataFetcher()
            with patch.object(
                fetcher._yahoo,
                "get_live_quote",
                return_value={"price": 150.0, "source": "yahoo_fast_info_last_price"},
            ):
                result = fetcher.get_realtime_quote("AAPL")
            assert result["source"] == "yahoo_quote_fallback"


class TestFinnhubDataFetcher:
    def test_get_company_profile_success(self):
        fetcher = FinnhubDataFetcher()
        mock_data = {
            "name": "Apple Inc",
            "finnhubIndustry": "Technology",
            "industry": "Consumer Electronics",
            "marketCapitalization": 2800,
            "country": "US",
            "ipo": "1980-12-12",
        }
        with patch.object(fetcher, "_request", return_value=mock_data):
            result = fetcher.get_company_profile("AAPL")
        assert result["name"] == "Apple Inc"
        assert result["sector"] == "Technology"
        assert result["source"] == "finnhub"

    def test_get_eps_surprise_success(self):
        fetcher = FinnhubDataFetcher()
        mock_data = [
            {"period": "2024-Q1", "actual": 1.5, "estimate": 1.4, "surprise": 0.1},
            {"period": "2024-Q2", "actual": 1.6, "estimate": 1.6, "surprise": 0.0},
        ]
        with patch.object(fetcher, "_request", return_value=mock_data):
            df = fetcher.get_eps_surprise("AAPL")
        assert len(df) == 2
        assert df.iloc[0]["surprise_pct"] == pytest.approx(7.14, abs=0.1)


class TestNewsDataFetcher:
    def test_get_headlines_success(self):
        fetcher = NewsDataFetcher()
        mock_data = {
            "status": "ok",
            "articles": [
                {"title": "Semis rally", "description": "Chips up", "source": {"name": "Reuters"},
                 "publishedAt": "2024-01-01T00:00:00Z", "url": "http://example.com/1"},
                {"title": "NVDA earnings", "description": "Beat", "source": {"name": "Bloomberg"},
                 "publishedAt": "2024-01-02T00:00:00Z", "url": "http://example.com/2"},
            ],
        }
        with patch.object(fetcher, "_request", return_value=mock_data):
            headlines = fetcher.get_headlines("SOXL", days_back=1)
        assert len(headlines) == 2
        assert headlines[0]["source"] == "Reuters"

    def test_get_sentiment_score(self):
        fetcher = NewsDataFetcher()
        headlines = [
            {"title": "Great news for semiconductors", "description": "Bullish outlook"},
            {"title": "Terrible quarter", "description": "Bearish outlook"},
        ]
        result = fetcher.get_sentiment_score(headlines)
        assert "compound_avg" in result
        assert "signal" in result
        assert result["headlines_analyzed"] == 2


class TestYahooDataFetcher:
    def test_get_batch_prices(self):
        fetcher = YahooDataFetcher()
        with patch.object(fetcher, "get_data", return_value=_make_synthetic_ohlcv(5)):
            prices = fetcher.get_batch_prices(["AAPL", "MSFT"])
        assert "AAPL" in prices
        assert "MSFT" in prices
        assert prices["AAPL"] > 0


# ═══════════════════════════════════════════════════════════════════
# Backtest Pipeline Tests
# ═══════════════════════════════════════════════════════════════════

class TestBacktestPipeline:
    def test_backtest_on_synthetic_data(self):
        """Run backtest engine on 5 days of synthetic data (should yield 0 trades due to short history)."""
        df = _make_synthetic_ohlcv(5)
        engine = BacktestEngine()
        ind_engine = IndicatorEngine()
        scorer = SOXLSetupScorer()
        trades = engine.simulate("TEST", df, ind_engine, scorer)
        # 5 days is way below the 60-bar minimum, so no trades expected
        assert trades == []

    def test_backtest_on_120_days(self):
        """Run backtest on 120 days of synthetic data — should not crash."""
        df = _make_synthetic_ohlcv(120)
        engine = BacktestEngine()
        ind_engine = IndicatorEngine()
        scorer = SOXLSetupScorer()
        trades = engine.simulate("TEST", df, ind_engine, scorer)
        # May or may not produce trades depending on A+ filter; just verify no crash
        assert isinstance(trades, list)
        metrics = engine.metrics(trades)
        assert "trades" in metrics


# ═══════════════════════════════════════════════════════════════════
# Alert System Tests
# ═══════════════════════════════════════════════════════════════════

class TestAlertSystem:
    def test_discord_webhook_mock(self):
        """Simulate sending a Discord alert with mocked requests."""
        import requests
        with patch.dict(os.environ, {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/fake"}):
            with patch.object(requests, "post", return_value=_make_mock_response(204, {})) as mock_post:
                from src.webhook_server import _log_alert
                _log_alert("Test", "Unit test alert")
                # The _log_alert does not send to Discord; it just logs in-memory.
                # Verify the alert was recorded.
                from src import webhook_server
                assert any(a["message"] == "Unit test alert" for a in webhook_server._alert_log)


# ═══════════════════════════════════════════════════════════════════
# Model Save / Load Tests
# ═══════════════════════════════════════════════════════════════════

class TestModelSaveLoad:
    def test_roundtrip(self):
        """Train a model on synthetic data, save, load, and compare predictions."""
        df = _make_synthetic_ohlcv(60)
        predictor = MLPredictor()
        trained = predictor.train("TEST", df)
        if not trained:
            pytest.skip("Insufficient synthetic data for training")

        pred_before = predictor.predict("TEST", df)
        assert pred_before["model_trained"] is True

        with tempfile.NamedTemporaryFile(suffix=".pkl", delete=False) as f:
            path = f.name
        try:
            predictor.save(path)
            loaded = MLPredictor.load(path)
            pred_after = loaded.predict("TEST", df)
            assert pred_after["model_trained"] is True
            assert pred_after["up_probability"] == pytest.approx(pred_before["up_probability"], abs=1e-6)
        finally:
            os.remove(path)

    def test_load_nonexistent_file(self):
        """Loading a non-existent file should raise FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            MLPredictor.load("/tmp/nonexistent_model_12345.pkl")
