"""Phase M1 — Fundamentals Analyst blueprint lock."""

from __future__ import annotations

import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.fundamentals_blueprint import BLUEPRINT_WEIGHT_TOTAL, FUNDAMENTALS_CATEGORY_KEYS
from src.opportunity.analyst_reports import build_analyst_reports, enrich_analyst_reports
from src.opportunity.research_board import build_research_board_narrative
from src.opportunity.scoring import rank_opportunities
from src.strategy.company_evaluation import clear_company_evaluation_cache, enrich_company_evaluation
from src.strategy.fundamentals_analyst import (
    apply_fundamentals_blueprint,
    build_fundamentals_analyst_report,
)

STRONG_FUND = {
    "available": True,
    "ticker": "NVDA",
    "market_cap": 2500e9,
    "profit_margin": 0.55,
    "operating_margin": 0.45,
    "revenue_growth": 0.35,
    "earnings_growth": 0.40,
    "total_cash": 20e9,
    "total_debt": 10e9,
    "free_cashflow": 25e9,
    "sector": "Technology",
    "trailing_pe": 45.0,
    "beta": 1.6,
    "average_volume": 40_000_000,
    "fundamentals_sources": ["yahoo"],
}

WEAK_FUND = {
    "available": True,
    "ticker": "WEAK",
    "market_cap": 400e6,
    "profit_margin": -0.12,
    "operating_margin": -0.15,
    "revenue_growth": -0.18,
    "earnings_growth": -0.25,
    "total_cash": 50e6,
    "total_debt": 3e9,
    "free_cashflow": -300e6,
    "sector": "Technology",
    "trailing_pe": 0,
    "beta": 2.4,
    "average_volume": 150_000,
    "fundamentals_sources": ["yahoo"],
}


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "sector": "Technology",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "primary_trend": "strong_bullish",
        "technical_features": {"trend_strength": "strong", "volume_regime": "high", "obv_trend": "rising"},
        "catalyst_score": 60.0,
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_company_evaluation_cache()
    yield
    clear_company_evaluation_cache()


class TestFundamentalsBlueprintConfig:
    def test_weights_total_100(self):
        assert BLUEPRINT_WEIGHT_TOTAL == 100
        assert len(FUNDAMENTALS_CATEGORY_KEYS) == 13


class TestFundamentalsBlueprintScoring:
    def test_strong_company_strong_foundation_label(self):
        out = apply_fundamentals_blueprint(_base_record(ticker="NVDA"), STRONG_FUND)
        assert out["fundamentals_foundation_label"] in ("Elite Foundation", "Strong Foundation")
        assert out["fundamentals_letter_grade"] in ("A+", "A")
        assert out["company_evaluation_score"] is not None
        assert out["company_evaluation_score"] >= 80

    def test_weak_company_weak_or_avoid_label(self):
        out = apply_fundamentals_blueprint(_base_record(ticker="WEAK"), WEAK_FUND)
        assert out["fundamentals_foundation_label"] in ("Weak Foundation", "Avoid / Broken Story")
        assert out["company_evaluation_score"] is not None
        assert out["company_evaluation_score"] < 60

    def test_etf_foundation_na(self):
        out = apply_fundamentals_blueprint(
            _base_record(ticker="SOXL", scan_group="primary_leveraged_etfs"),
            {"available": True, "is_etf": True, "quote_type": "ETF"},
        )
        assert out["company_evaluation_label"] == "ETF / Foundation N/A"
        assert out["fundamentals_foundation_label"] == "ETF / Foundation N/A"

    def test_missing_data_does_not_crash(self):
        out = apply_fundamentals_blueprint(_base_record(ticker="ZZZZ"), {"available": False})
        assert out["company_evaluation_label"] == "Missing Data"
        assert out["fundamentals_blueprint"]["missing_data"]

    def test_analyst_fundamentals_required_fields(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND, "ticker": "AMD"},
        ):
            enriched = {**rec, **enrich_company_evaluation(rec)}
        desk = build_analyst_reports(enriched)["fundamentals"]
        for key in (
            "fundamentals_score",
            "fundamentals_grade",
            "company_label",
            "category_scores",
            "strengths",
            "risks",
            "missing_data",
            "fundamentals_confidence",
            "fundamentals_summary",
        ):
            assert key in desk
        assert isinstance(desk["category_scores"], dict)
        assert len(desk["category_scores"]) == 13

    def test_research_board_reads_fundamentals_summary(self):
        rec = _base_record(company_evaluation_label="Strong Foundation", company_evaluation_score=85.0)
        reports = build_analyst_reports(rec)
        board = build_research_board_narrative(rec, reports)
        assert board["final_research_summary"]
        assert reports["fundamentals"]["fundamentals_summary"].startswith("Fundamentals desk:")

    def test_rank_pipeline_legacy_fields(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND, "ticker": "AMD"},
        ):
            ranked = rank_opportunities([rec])[0]
        assert "company_evaluation_label" in ranked
        assert "fundamentals_blueprint" in ranked
        assert ranked["analyst_reports"]["fundamentals"]["category_scores"]


class TestExampleTickerOutputs:
    """Document-style examples using mocked fundamentals (no live API)."""

    def test_example_outputs_amd_nvda_pltr(self):
        examples = {
            "AMD": STRONG_FUND | {"ticker": "AMD", "market_cap": 180e9, "revenue_growth": 0.12},
            "NVDA": STRONG_FUND,
            "PLTR": {
                **STRONG_FUND,
                "ticker": "PLTR",
                "market_cap": 60e9,
                "profit_margin": 0.08,
                "revenue_growth": 0.22,
                "earnings_growth": 0.05,
            },
        }
        for symbol, fund in examples.items():
            out = apply_fundamentals_blueprint(_base_record(ticker=symbol), fund)
            desk = build_fundamentals_analyst_report({**_base_record(ticker=symbol), **out})
            assert desk["fundamentals_summary"]
            assert desk["company_label"] == out["fundamentals_foundation_label"]
