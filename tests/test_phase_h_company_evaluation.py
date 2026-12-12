"""Phase H — Company evaluation framework."""

import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.options_scoring import compute_watchlist_score
from src.opportunity.scoring import rank_opportunities
from src.strategy.company_evaluation import (
    clear_company_evaluation_cache,
    enrich_company_evaluation,
    fetch_yahoo_fundamentals,
    is_etf_instrument,
)


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "scan_group": "semiconductor_leaders",
        "sector": "Technology",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": False,
        "primary_trend": "strong_bullish",
        "technical_features": {
            "trend_strength": "strong",
            "volume_regime": "high",
            "obv_trend": "rising",
            "rsi": 58.0,
        },
        "data_sources": {"fundamentals": "missing", "earnings": "missing"},
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


STRONG_FUND = {
    "available": True,
    "market_cap": 250e9,
    "profit_margin": 0.22,
    "operating_margin": 0.18,
    "revenue_growth": 0.18,
    "earnings_growth": 0.15,
    "total_cash": 8e9,
    "total_debt": 2e9,
    "free_cashflow": 5e9,
    "sector": "Technology",
    "trailing_pe": 35.0,
    "beta": 1.4,
    "average_volume": 50_000_000,
}

WEAK_FUND = {
    "available": True,
    "market_cap": 800e6,
    "profit_margin": -0.05,
    "operating_margin": -0.08,
    "revenue_growth": -0.12,
    "earnings_growth": -0.20,
    "total_cash": 100e6,
    "total_debt": 2e9,
    "free_cashflow": -200e6,
    "sector": "Technology",
    "trailing_pe": 0,
    "beta": 2.1,
    "average_volume": 200_000,
}


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_company_evaluation_cache()
    yield
    clear_company_evaluation_cache()


class TestPhaseHCompanyEvaluation:
    def test_missing_data_does_not_crash(self):
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={"available": False, "ticker": "ZZZZ"},
        ):
            out = enrich_company_evaluation(_base_record(ticker="ZZZZ"))
        assert out["company_evaluation_label"] == "Missing Data"
        assert out["company_evaluation_score"] is None
        assert out["company_score"] is None

    def test_etf_gets_foundation_na(self):
        rec = _base_record(ticker="SOXL", scan_group="primary_leveraged_etfs")
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={"available": True, "is_etf": True, "quote_type": "ETF"},
        ):
            out = enrich_company_evaluation(rec)
        assert out["company_evaluation_label"] == "ETF / Foundation N/A"
        assert out["company_evaluation_score"] is None
        assert is_etf_instrument("SOXL", rec)

    def test_weak_company_gets_warning(self):
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**WEAK_FUND, "ticker": "WEAK"},
        ):
            out = enrich_company_evaluation(_base_record(ticker="WEAK"))
        assert out["company_evaluation_label"] in (
            "Weak Foundation",
            "Avoid / Broken Story",
        )
        assert len(out["company_warnings"]) >= 1

    def test_strong_company_label(self):
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND, "ticker": "NVDA"},
        ):
            out = enrich_company_evaluation(_base_record(ticker="NVDA"))
        assert out["company_evaluation_label"] in (
            "Strong Foundation",
            "Good Speculative",
            "Elite Foundation",
        )
        assert out.get("fundamentals_foundation_label") in (
            "Elite Foundation",
            "Strong Foundation",
            "Good Speculative",
        )
        assert out["company_score"] == out["company_evaluation_score"]
        assert out["company_evaluation_score"] is not None

    def test_strong_company_boosts_watchlist_score(self):
        base = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND, "ticker": "AMD"},
        ):
            strong = {**base, **enrich_company_evaluation(base)}
        neutral = {**base, "company_evaluation_label": "Neutral"}
        assert compute_watchlist_score(strong) > compute_watchlist_score(neutral)

    def test_company_score_in_ranked_json(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND, "ticker": "AMD"},
        ):
            ranked = rank_opportunities([rec])
        assert "company_score" in ranked[0]
        assert "company_evaluation_label" in ranked[0]
        assert ranked[0]["company_score"] is not None

    def test_fetch_yahoo_handles_failure(self):
        with patch("yfinance.Ticker", side_effect=RuntimeError("network")):
            clear_company_evaluation_cache()
            data = fetch_yahoo_fundamentals("FAIL")
        assert data.get("available") is False
