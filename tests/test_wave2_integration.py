"""Wave 2 — Massive/Polygon live quotes, Alpha Vantage merge, sentiment, Finnhub EPS."""

import os
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data.market_data_service import MarketDataService, _classify_freshness
from src.data_fetchers.polygon_fetcher import PolygonDataFetcher
from src.journal.sentiment_fields import enrich_record_sentiment
from src.strategy.company_evaluation import merge_fundamentals, fetch_merged_fundamentals
from src.strategy.catalyst_intelligence import _finnhub_eps_context


class TestMassivePolygonLiveQuote:
    def test_massive_snapshot_freshness(self):
        assert _classify_freshness(
            bar_age_days=0, live_source="massive_snapshot", quote_vs_close_pct=0.5
        ) == "realtime"

    def test_market_data_tries_massive_first(self):
        svc = MarketDataService(cache_ttl=1)
        massive = MagicMock()
        massive.get_realtime_quote.return_value = {
            "last": 150.0,
            "source": "massive",
            "timestamp": 1_700_000_000_000,
        }
        svc._quote_fetchers = [massive]
        price, source, _ = svc._fetch_live_quote("NVDA")
        assert price == 150.0
        assert source == "massive_snapshot"


class TestAlphaVantageMerge:
    def test_merge_fills_yahoo_gaps(self):
        yahoo = {"available": True, "revenue_growth": None, "profit_margin": 0.1}
        alpha = {"available": True, "revenue_growth": 0.15, "profit_margin": None}
        merged = merge_fundamentals(yahoo, alpha)
        assert merged["revenue_growth"] == 0.15
        assert merged["profit_margin"] == 0.1
        assert "yahoo" in merged["fundamentals_sources"]
        assert "alpha_vantage" in merged["fundamentals_sources"]

    def test_fetch_merged_cached(self):
        with patch(
            "src.strategy.company_evaluation._fetch_yahoo_uncached",
            return_value={"available": True, "ticker": "AMD"},
        ), patch(
            "src.strategy.company_evaluation.fetch_alpha_vantage_fundamentals",
            return_value={"available": False},
        ):
            from src.strategy import company_evaluation as ce

            ce.clear_company_evaluation_cache()
            out = fetch_merged_fundamentals("AMD")
            assert out["available"] is True


class TestSentimentOnRecord:
    def test_enrich_record_sentiment_fields(self):
        record = {"ticker": "AMD", "data_sources": {"news": "missing"}}
        sentiment = {
            "combined": 0.42,
            "signal": "bullish",
            "strength": 0.42,
            "data_status": "available",
            "finnhub": {"score": 0.5, "mentions": 8, "source": "finnhub_news", "data_status": "available"},
            "newsapi": {"score": 0.3, "mentions": 5, "source": "newsapi", "data_status": "available"},
        }
        updates = enrich_record_sentiment(record, sentiment)
        assert updates["sentiment_score"] == 0.42
        assert updates["sentiment_signal"] == "bullish"
        assert updates["data_sources"]["news"] == "available"
        assert updates["data_integrations"]["sentiment"] == "available"
        assert updates["news_mention_count"] == 13


class TestFinnhubEps:
    def test_finnhub_eps_on_record(self):
        df = pd.DataFrame(
            [{"period": "2026Q1", "actual": 1.2, "estimate": 1.0, "surprise_pct": 20.0}]
        )
        with patch(
            "src.data_fetchers.finnhub_fetcher.FinnhubDataFetcher.get_eps_surprise",
            return_value=df,
        ), patch.dict(os.environ, {"FINNHUB_API_KEY": "test-token"}):
            out = _finnhub_eps_context("AMD")
        assert out["finnhub_eps_available"] is True
        assert out["eps_surprise_pct"] == 20.0
        assert "Positive" in out["eps_surprise_label"]

    def test_finnhub_eps_missing_no_crash(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FINNHUB_API_KEY", None)
            out = _finnhub_eps_context("ZZZZ")
        assert out["eps_surprise_label"] == "Missing Data"
