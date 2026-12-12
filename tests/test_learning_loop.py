"""Tests for JOURNAL1 learning loop."""

from __future__ import annotations

from unittest.mock import patch

from src.research.learning_loop import run_learning_loop_report


def test_learning_loop_does_not_change_rules():
    entries = [
        {
            "ticker": "PLTR",
            "research_type": "Blocked Candidate",
            "blocked_reasons": ["BAD_DATA"],
            "outcome": {"outcome_label": "Invalidation Hit"},
        }
    ]
    with patch("src.research.learning_loop.list_entries", return_value=entries):
        payload = run_learning_loop_report()
    assert payload["auto_change_strategy"] is False
    assert payload["auto_weaken_gates"] is False
    assert payload["correct_blockers"]


def test_dashboard_journal_route():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    client = TestClient(app)
    r = client.get("/research/journal", follow_redirects=True)
    assert r.status_code == 200
    assert "Research Journal" in r.text
    assert "app-header" in r.text
    assert "/static/thesisiq.css" in r.text
    assert "← Research board" not in r.text
