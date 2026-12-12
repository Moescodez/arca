"""Tests for Catalyst Research Engine — delegates to Earnings Intelligence."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from configs.catalyst_research import (
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    SOURCE_FINNHUB,
    SOURCE_FINNHUB_NEWS,
    SOURCE_QUARTR_MANUAL,
    SOURCE_SEC_EDGAR,
)
from src.strategy.catalyst_research_engine import (
    clear_catalyst_research_cache,
    enrich_catalyst_research,
    is_document_context_available,
)


@pytest.fixture(autouse=True)
def _clear_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.earnings_intelligence.cache.EARNINGS_INTEL_CACHE_DIR",
        tmp_path / "earnings_intelligence",
    )
    clear_catalyst_research_cache()
    yield
    clear_catalyst_research_cache()


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "sec_filings_available": False,
        "finnhub_eps_available": False,
        "fundamentals_snapshot": {"available": True, "fundamentals_sources": ["yahoo"]},
        "data_integrations": {},
    }
    rec.update(overrides)
    return rec


def _patch_merge(*, manual=None, sec=None, fh=None, news=None, fund=None):
    return patch.multiple(
        "src.earnings_intelligence.merge",
        fetch_manual_note=lambda t: manual,
        fetch_sec_context=lambda t: sec or {"available": False},
        fetch_finnhub_earnings=lambda t: fh or {"available": False},
        fetch_finnhub_news=lambda t: news or {"available": False, "headlines": []},
        fetch_fundamentals_context=lambda t, record=None: fund or {"available": False},
    )


def test_missing_ticker_returns_missing_fields():
    out = enrich_catalyst_research({"ticker": ""})
    assert out["catalyst_research_available"] is False
    assert out["document_context_available"] is False
    assert out["data_integrations"]["catalyst_research"] == "missing"


def test_manual_quartr_override_takes_priority():
    note = {
        "ticker": "AMD",
        "quarter": "Q1 2026",
        "management_tone_label": "Bullish",
        "earnings_quality_label": "Strong",
        "bullish_points": "Data center demand",
        "bearish_points": "China risk",
        "quartr_research_summary": "Strong quarter. Raised guidance.",
        "guidance_comment": "Raised full-year outlook",
    }
    with _patch_merge(manual=note), patch("src.earnings_intelligence.engine.write_cache"):
        out = enrich_catalyst_research(_base_record())

    assert out["catalyst_research_available"] is True
    assert out["catalyst_research_source"] == SOURCE_QUARTR_MANUAL
    assert out["catalyst_research_confidence"] == CONFIDENCE_HIGH
    assert out["document_context_available"] is True
    assert out["quartr_summary_available"] is True
    assert out["management_tone_label"] == "Bullish"
    assert out["quartr_bullish_points"] == "Data center demand"
    assert out["data_integrations"]["catalyst_research"] == "available"
    assert out["data_integrations"]["quartr_research"] == "available"


def test_automated_merge_sec_and_finnhub_eps():
    sec = {
        "available": True,
        "document_excerpt": "AMD reported strong data center revenue growth. Outlook positive.",
        "guidance_comment": "Expect continued AI demand",
        "management_tone_label": "Bullish",
        "earnings_quality_label": "Strong",
        "key_risks": "export controls",
        "latest_8k_date": "2026-04-29",
    }
    fh = {
        "available": True,
        "last_earnings_date": "2026-04-29",
        "eps_surprise_label": "Strong Positive Surprise",
        "eps_surprise_pct": 8.5,
    }
    with _patch_merge(manual=None, sec=sec, fh=fh), patch("src.earnings_intelligence.engine.write_cache"):
        out = enrich_catalyst_research(_base_record())

    assert out["catalyst_research_available"] is True
    assert out["document_context_available"] is True
    assert out["quartr_summary_available"] is False
    assert out["catalyst_research_confidence"] == CONFIDENCE_HIGH
    assert SOURCE_SEC_EDGAR in (out.get("catalyst_research_sources") or [])
    assert SOURCE_FINNHUB in (out.get("catalyst_research_sources") or [])
    assert "EPS" in (out.get("catalyst_research_summary") or "")
    assert out["management_tone_label"] == "Bullish"
    assert out["quartr_bullish_points"]
    assert out["data_integrations"]["catalyst_research"] == "available"


def test_automated_merge_includes_finnhub_news():
    fh = {
        "available": True,
        "eps_surprise_label": "Weak Positive Surprise",
        "eps_surprise_pct": 2.1,
    }
    news = {
        "available": True,
        "headlines": ["AMD beats estimates on AI chip demand"],
        "sentiment_label": "positive",
    }

    with _patch_merge(manual=None, fh=fh, news=news), patch("src.earnings_intelligence.engine.write_cache"):
        out = enrich_catalyst_research(_base_record())

    assert out["catalyst_research_available"] is True
    assert SOURCE_FINNHUB in (out.get("catalyst_research_sources") or [])
    assert "finnhub_news" in (out.get("catalyst_research_sources") or [])
    assert out["news_headline"] == "AMD beats estimates on AI chip demand"
    assert out["catalyst_research_confidence"] in (CONFIDENCE_MEDIUM, CONFIDENCE_HIGH)


def test_no_sources_returns_missing_integration():
    with _patch_merge(manual=None), patch("src.earnings_intelligence.engine.write_cache"):
        out = enrich_catalyst_research(_base_record())

    assert out["catalyst_research_available"] is False
    assert out["data_integrations"]["catalyst_research"] == "missing"


def test_is_document_context_available_unified_flag():
    assert is_document_context_available({"document_context_available": True}) is True
    assert is_document_context_available({"catalyst_research_available": True}) is True
    assert is_document_context_available({"earnings_intelligence_available": True}) is True
    assert is_document_context_available({"sec_filings_available": True}) is True
    assert is_document_context_available({}) is False


def test_etf_skips_catalyst_research():
    with patch("src.strategy.company_evaluation.is_etf_instrument", return_value=True):
        out = enrich_catalyst_research({"ticker": "SOXL", "data_integrations": {}})
    assert out["catalyst_research_source"] == "etf_not_applicable"
    assert out["document_context_available"] is False


def test_scoring_pipeline_uses_catalyst_research(monkeypatch):
    """rank_opportunities wires enrich_catalyst_research (not legacy-only Quartr)."""
    from src.opportunity.scoring import rank_opportunities

    captured = {}

    def _fake_enrich(record):
        captured["called"] = True
        return {
            "catalyst_research_available": True,
            "document_context_available": True,
            "catalyst_research_source": "test",
            "data_integrations": {"catalyst_research": "available"},
        }

    monkeypatch.setattr(
        "src.strategy.catalyst_research_engine.enrich_catalyst_research",
        _fake_enrich,
    )

    rec = {
        "ticker": "AMD",
        "setup_label": "B",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "risk_plan": {"rr_quality": "OK"},
    }

    with patch("src.opportunity.analyst_reports.enrich_analyst_reports", side_effect=lambda r: r), patch(
        "src.strategy.company_evaluation.enrich_company_evaluation",
        return_value={},
    ), patch(
        "src.strategy.catalyst_intelligence.enrich_catalyst_intelligence",
        return_value={},
    ), patch(
        "src.strategy.sec_catalyst_enrichment.enrich_sec_document_context",
        return_value={},
    ), patch(
        "src.strategy.fundamentals_analyst.refresh_fundamentals_after_catalyst_research",
        return_value={},
    ), patch(
        "src.strategy.move_attribution.enrich_move_attribution",
        return_value={},
    ), patch(
        "src.strategy.catalyst_quartr_analyst.apply_catalyst_quartr_blueprint",
        return_value={},
    ), patch(
        "src.opportunity.discount_zone.enrich_discount_zone",
        return_value={},
    ), patch(
        "src.opportunity.options_scoring.enrich_opportunity_scores",
        return_value={},
    ), patch(
        "src.opportunity.score_calibration.enrich_score_calibration",
        return_value={},
    ), patch(
        "src.opportunity.setup_style.enrich_setup_style",
        return_value={},
    ), patch(
        "src.opportunity.watch_reason_tracker.enrich_watch_reason_tracker",
        return_value={},
    ), patch(
        "src.opportunity.confidence_scoring.enrich_confidence_scoring",
        return_value={},
    ), patch(
        "src.opportunity.options_chain_checklist.enrich_options_chain_checklist",
        return_value={},
    ), patch(
        "src.opportunity.backtest_validation.enrich_backtest_validation",
        return_value={},
    ), patch(
        "src.strategy.technical_analyst.apply_technical_blueprint",
        return_value={},
    ), patch(
        "src.opportunity.decision_summary.build_decision_summary",
        return_value={},
    ):
        ranked = rank_opportunities([rec])

    assert captured.get("called") is True
    assert ranked[0].get("catalyst_research_available") is True
