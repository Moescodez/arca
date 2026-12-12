"""Tests for Earnings Intelligence (Quartr replacement)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from src.earnings_intelligence.heuristics import (
    build_revenue_comment,
    fiscal_quarter_from_date,
)
from src.earnings_intelligence.merge import merge_earnings_document
from src.earnings_intelligence.engine import enrich_earnings_intelligence


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.earnings_intelligence.cache.EARNINGS_INTEL_CACHE_DIR",
        tmp_path / "earnings_intelligence",
    )


def test_fiscal_quarter_from_date():
    assert fiscal_quarter_from_date("2026-05-20") == "2026Q2"


def test_build_revenue_comment_eps():
    text = build_revenue_comment(eps_label="Strong Positive Surprise", eps_surprise=8.2)
    assert "Strong Positive Surprise" in text
    assert "+8.2" in text


def test_merge_earnings_document_automated():
    sec = {
        "available": True,
        "document_excerpt": "Company reported record revenue and strong demand. Outlook remains positive.",
        "guidance_comment": "expects continued growth",
        "management_tone_label": "Bullish",
        "earnings_quality_label": "Strong",
        "key_risks": "competition in AI chips",
        "latest_8k_date": "2026-05-20",
    }
    fh = {
        "available": True,
        "last_earnings_date": "2026-05-20",
        "eps_surprise_label": "Strong Positive Surprise",
        "eps_surprise_pct": 6.5,
    }
    news = {"available": True, "headlines": ["NVDA beats earnings estimates", "Analysts question margin outlook"]}
    fund = {"available": True, "revenue_growth": 0.12, "earnings_growth": 0.18, "operating_margin": 0.45}

    with patch("src.earnings_intelligence.merge.fetch_manual_note", return_value=None), patch(
        "src.earnings_intelligence.merge.fetch_sec_context", return_value=sec
    ), patch("src.earnings_intelligence.merge.fetch_finnhub_earnings", return_value=fh), patch(
        "src.earnings_intelligence.merge.fetch_finnhub_news", return_value=news
    ), patch(
        "src.earnings_intelligence.merge.fetch_fundamentals_context", return_value=fund
    ):
        doc = merge_earnings_document("NVDA")

    assert doc.available is True
    assert doc.quarter == "2026Q2"
    assert doc.revenue_comment
    assert doc.guidance_comment
    assert doc.bullish_points
    assert doc.analyst_questions_summary
    assert doc.transcript_confidence in ("high", "medium", "low")
    assert doc.management_tone_label == "Bullish"


def test_enrich_earnings_intelligence_record_fields():
    sec = {
        "available": True,
        "document_excerpt": "beat estimates with strong revenue growth",
        "guidance_comment": "raised outlook",
        "management_tone_label": "Bullish",
        "earnings_quality_label": "Strong",
        "key_risks": "",
        "latest_8k_date": "2026-04-28",
    }
    fh = {
        "available": True,
        "last_earnings_date": "2026-04-28",
        "eps_surprise_label": "Weak Positive Surprise",
        "eps_surprise_pct": 2.1,
    }
    news = {"available": True, "headlines": ["META beats on revenue"]}
    fund = {"available": True, "revenue_growth": 0.16}

    with patch("src.earnings_intelligence.merge.fetch_manual_note", return_value=None), patch(
        "src.earnings_intelligence.merge.fetch_sec_context", return_value=sec
    ), patch("src.earnings_intelligence.merge.fetch_finnhub_earnings", return_value=fh), patch(
        "src.earnings_intelligence.merge.fetch_finnhub_news", return_value=news
    ), patch(
        "src.earnings_intelligence.merge.fetch_fundamentals_context", return_value=fund
    ), patch("src.earnings_intelligence.engine.write_cache"):
        out = enrich_earnings_intelligence({"ticker": "META"})

    assert out.get("earnings_intelligence_available") is True
    assert out.get("catalyst_research_available") is True
    assert out.get("document_context_available") is True
    assert out.get("quartr_bullish_points")
    assert out.get("analyst_questions_summary")
    assert out.get("guidance_comment")


def test_manual_override_wins():
    manual = {
        "ticker": "AMD",
        "quarter": "2026Q1",
        "earnings_date": "2026-04-29",
        "revenue_comment": "Manual revenue beat",
        "guidance_comment": "Manual guidance raise",
        "management_tone_label": "Bullish",
        "earnings_quality_label": "Strong",
        "bullish_points": "Data center strength",
        "bearish_points": "Competition",
        "quartr_research_summary": "Manual override summary",
        "transcript_confidence": "high",
    }
    with patch("src.earnings_intelligence.merge.fetch_manual_note", return_value=manual), patch(
        "src.earnings_intelligence.engine.write_cache"
    ):
        out = enrich_earnings_intelligence({"ticker": "AMD"})

    assert out.get("quartr_summary_available") is True
    assert out.get("catalyst_research_source") == "quartr_manual"
    assert "Manual revenue beat" in (out.get("revenue_comment") or "")
