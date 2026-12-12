"""Tests for DASHBOARD-POLISH1 command center panels."""

from __future__ import annotations

from unittest.mock import patch

from src.app.research_dashboard import (
    _load_ai_evaluation_board,
    _load_manual_review_queue,
    build_research_board_payload,
)


def test_manual_review_queue_filters():
    rows = [
        {"ticker": "PLTR", "manual_review_required": True, "manual_review_priority": "high", "thesis_grade": "Mixed"},
        {"ticker": "AMD", "manual_review_required": False, "manual_review_priority": "low"},
    ]
    queue = _load_manual_review_queue(rows)
    assert len(queue) == 1
    assert queue[0]["ticker"] == "PLTR"


def test_board_payload_includes_polish_panels():
    with patch("src.app.research_dashboard.load_latest_research_records", return_value=([], "none", None)), patch(
        "src.app.research_dashboard._load_journal_panel", return_value={"entries": []}
    ), patch("src.app.research_dashboard._load_manual_review_queue", return_value=[]), patch(
        "src.app.research_dashboard._load_ai_evaluation_board", return_value={"evaluations": []}
    ), patch(
        "src.app.research_dashboard._load_pro_dashboard_links", return_value={}
    ), patch("src.app.research_dashboard._load_system_status_brief", return_value={"available": False}):
        payload = build_research_board_payload()
    assert "manual_review_queue" in payload
    assert "ai_evaluation_board" in payload
    assert "blocked_candidates" in payload
    assert "pro_dashboard_links" in payload


def test_ai_evaluation_board_empty():
    board = _load_ai_evaluation_board([{"ticker": "ZZZZZZ"}])
    assert board["evaluated_count"] == 0


def test_research_route_has_command_center_panels():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    r = client.get("/research?tab=markets")
    assert r.status_code == 200
    assert "Research Terminal" in r.text or "Stock screener" in r.text
    assert "Daily Brief" in r.text or "Watchlist" in r.text
    assert "manualReviewBtn" in r.text or "Manual review" in r.text
    assert "Market context" in r.text
    assert "buy" not in r.text.lower() or "not financial advice" in r.text.lower()
