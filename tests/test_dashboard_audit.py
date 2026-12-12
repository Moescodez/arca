"""Tests for dashboard audit command."""

from __future__ import annotations

from unittest.mock import patch

from src.app.dashboard_audit import audit_research_board_payload, audit_routes, run_dashboard_audit


def test_audit_board_payload_has_checks():
    checks = audit_research_board_payload()
    assert len(checks) >= 5
    panels = {c["panel"] for c in checks}
    assert "top5" in panels
    assert "source_health" in panels


def test_audit_routes_no_crash():
    checks = audit_routes("PLTR")
    assert checks
    assert all(c.get("crash") is not True for c in checks)


def test_dashboard_audit_catches_structure():
    with patch("src.app.dashboard_audit.audit_research_board_payload", return_value=[{"panel": "top5", "status": "empty", "fix_command": "python main.py full-cycle-run"}]), patch(
        "src.app.dashboard_audit.audit_ticker_payload", return_value=[{"panel": "ai_evaluation", "status": "ok"}]
    ), patch("src.app.dashboard_audit.audit_routes", return_value=[{"route": "/research", "status": "ok", "http_status": 200}]), patch(
        "src.app.dashboard_audit.write_dashboard_audit_report", return_value={"json": "/tmp/da.json", "markdown": "/tmp/da.md"}
    ):
        payload = run_dashboard_audit("PLTR")
    assert payload.get("pipeline_status") in ("PASS", "WARNING", "FAIL")
    assert payload.get("missing_panels")
