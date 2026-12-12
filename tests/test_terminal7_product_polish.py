"""TERMINAL-7 — product polish and screenshot readiness tests."""

from __future__ import annotations

import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")
TICKER_TABS = (
    "overview", "company", "technicals", "patterns", "strategy_backtest",
    "risk_plan", "options_research", "confluence", "news_catalysts",
    "earnings_intel", "analysts", "ai_thesis", "journal",
)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app)


def test_research_command_center_sections(client):
    resp = client.get("/research")
    assert resp.status_code == 200
    text = resp.text
    assert "Research workspace" in text
    assert 'id="metrics"' in text
    assert 'id="market-screener"' in text
    assert "LOCAL RESEARCH" in text
    assert "/static/workspace.css" in text
    assert "Traceback" not in text
    for phrase in FORBIDDEN:
        assert phrase not in text.lower()


def test_research_ticker_amd_header(client):
    resp = client.get("/research/ticker/AMD")
    assert resp.status_code == 200
    text = resp.text
    assert "AMD" in text
    assert "ticker-header" in text
    assert "Research-only" in text
    assert "Traceback" not in text


@pytest.mark.parametrize("tab", TICKER_TABS)
def test_ticker_tabs_render_without_crash(tab):
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "AMD",
        "data_loaded": True,
        "active_tab": tab,
        "overview": {"final_research_status": "Mixed / Research", "company_name": "Advanced Micro Devices"},
        "company": {"source_status": "missing", "message": "x", "load_command": "python main.py company-research-packet --ticker AMD"},
        "technicals": {"source_status": "missing"},
        "patterns": {},
        "strategy_backtest": {},
        "risk_plan": {"source_status": "missing", "message": "x", "load_command": "python main.py build-risk-plan --ticker AMD"},
        "options_research": {"source_status": "missing", "load_command": "python main.py options-research --ticker AMD"},
        "confluence": {"source_status": "missing"},
        "news_catalysts": {"items": [], "load_command": "python main.py news-impact-report --ticker AMD"},
        "earnings_intel": {"source_status": "missing"},
        "analysts": {"source_status": "missing"},
        "ai_thesis": {"source_status": "missing"},
        "journal": {"entries": [], "load_command": "python main.py journal-add --ticker AMD"},
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "AMD" in html
    assert "Traceback" not in html
    if tab != "overview":
        assert "python main.py" in html


def test_empty_states_include_refresh_commands():
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "PLTR",
        "data_loaded": True,
        "active_tab": "options_research",
        "overview": {},
        "options_research": {"source_status": "missing", "message": "not loaded"},
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "options-research" in html
    assert "empty-state" in html


def test_screenshot_readiness_check_runs():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    report = run_screenshot_readiness_check()
    assert report.get("readiness_label") in ("READY_FOR_SCREENSHOTS", "READY_WITH_WARNINGS", "NOT_READY")
    assert isinstance(report.get("checks"), list)


def test_supervisor_page_loads(client):
    resp = client.get("/research/supervisor", follow_redirects=True)
    assert resp.status_code == 200
    assert "Traceback" not in resp.text


def test_deployment_routes_still_work(client):
    for route in ("/healthz", "/ready"):
        resp = client.get(route)
        assert resp.status_code in (200, 503)


def test_dashboard_no_debug_clutter(client):
    resp = client.get("/research")
    text = resp.text.lower()
    assert "traceback (most recent call last)" not in text
    assert '"error":' not in text or "json api" in text
