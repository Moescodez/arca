"""Tests for futuristic /research dashboard payloads and page."""

from __future__ import annotations

from unittest.mock import patch

from src.ui.research_dashboard_live import (
    build_ai_insights,
    build_chart_analytics,
    build_live_data_status,
)


def test_live_data_status_includes_session():
    records = [{"data_status": "OK"}, {"data_status": "BAD_DATA"}]
    live = build_live_data_status(records, source_health={"overall_status": "HEALTHY"})
    assert live["tickers_total"] == 2
    assert live["price_data_ok"] == 1
    assert live["price_data_bad"] == 1
    assert live["price_accuracy_pct"] == 50.0
    assert live["session_phase"] in (
        "regular",
        "premarket",
        "afterhours",
        "closed",
        "closed_weekend",
    )


def test_chart_analytics_series():
    rows = [
        {
            "ticker": "NVDA",
            "thesis_score": 72,
            "evidence_completeness_score": 80,
            "technical_grade": "A",
            "fundamentals_score": 85,
            "catalyst_score": 70,
            "thesis_grade": "Mixed / Research",
        }
    ]
    chart = build_chart_analytics(rows)
    assert chart["tickers"] == ["NVDA"]
    assert chart["thesis_scores"] == [72.0]
    assert chart["avg_completeness"] == 80.0


def test_ai_insights_not_empty():
    rows = [{"ticker": "AMD", "thesis_grade": "Mixed / Research", "technical_grade": "B", "evidence_completeness_label": "Partial"}]
    insights = build_ai_insights(rows, {"readiness_label": "PR Ready"})
    assert any("AMD" in i["text"] for i in insights)


def test_research_page_v2_markers():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    r = client.get("/research?tab=markets")
    assert r.status_code == 200
    assert "Research Terminal" in r.text or "Stock screener" in r.text
    assert "heroSection" in r.text or "hero-compact" in r.text
    assert "Daily Brief" in r.text or "Watchlist" in r.text
    assert "manualReviewBtn" in r.text or "Manual review" in r.text
    assert "Market context" in r.text
    assert "marketMoversStrip" in r.text or "Market movers" in r.text
    assert "feature-grid" in r.text or "feature-card" in r.text
    assert "ticker-chips" in r.text or "ticker-chip" in r.text


def test_board_api_includes_live_and_charts():
    with patch("src.app.research_dashboard.load_latest_research_records", return_value=([], "none", None)), patch(
        "src.app.research_dashboard._load_journal_panel", return_value={"entries": []}
    ), patch("src.app.research_dashboard._load_manual_review_queue", return_value=[]), patch(
        "src.app.research_dashboard._load_ai_evaluation_board", return_value={"evaluations": []}
    ), patch("src.app.research_dashboard._load_pro_dashboard_links", return_value={}), patch(
        "src.app.research_dashboard._load_system_status_brief", return_value={"available": False}
    ):
        from src.app.research_dashboard import build_research_board_payload

        payload = build_research_board_payload()
    assert "live_data_status" in payload
    assert "chart_analytics" in payload
    assert "ai_insights" in payload
