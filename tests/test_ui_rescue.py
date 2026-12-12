"""UI Rescue — professional redesign tests."""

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


def test_research_includes_professional_hero(client):
    resp = client.get("/research")
    assert resp.status_code == 200
    text = resp.text
    assert "Research workspace" in text
    assert "hero-banner" in text
    assert "Traceback" not in text


def test_research_dashboard_tv_screener_ui(client):
    resp = client.get("/research")
    text = resp.text
    assert "screener-controls" in text
    assert "tabs" in text
    assert "radar-grid" in text


def test_research_includes_metric_cards(client):
    resp = client.get("/research")
    assert 'id="metrics"' in resp.text


def test_research_primary_table_renders(client):
    resp = client.get("/research")
    text = resp.text
    assert "Research universe" in text
    assert 'id="market-screener"' in text


def test_css_file_loaded(client):
    resp = client.get("/research")
    assert "/static/workspace.css" in resp.text


def test_static_css_route(client):
    resp = client.get("/static/thesisiq.css")
    assert resp.status_code == 200
    assert "ThesisIQ Design System" in resp.text
    assert "--tv-green" in resp.text
    assert ".ticker-symbol-cell" in resp.text


def test_ticker_header_renders(client):
    resp = client.get("/research/ticker/AMD")
    assert resp.status_code == 200
    text = resp.text
    assert "ticker-header" in text or "ticker-profile-header" in text
    assert "ticker-logo" in text
    assert "breadcrumbs" in text
    assert "peer-carousel" in text or "peer-card" in text
    assert "AMD" in text


def test_ticker_logo_api(client):
    resp = client.get("/api/ticker-logo/NVDA")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ticker"] == "NVDA"
    assert "logo_url" in data
    assert "nvidia" in data["logo_url"]


def test_research_dashboard_screener_styles(client):
    resp = client.get("/research")
    text = resp.text
    assert 'id="market-screener"' in text
    assert 'id="universe-search"' in text
    assert 'id="universe-sort"' in text


def test_tab_navigation_renders(client):
    resp = client.get("/research/ticker/AMD")
    assert "tab-bar" in resp.text or "tabNavigation" in resp.text


def test_ai_thesis_source_grounded_sections():
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": "ai_thesis",
        "overview": {},
        "ai_thesis": {
            "source_status": "verified",
            "evaluation_mode": "rules_only",
            "guardrail_status": "ok",
            "ai_research_brief": "Brief",
            "bullish_thesis": "Bull",
            "bearish_thesis": "Bear",
            "evidence_used": ["technicals.json"],
        },
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "Source-Grounded AI Thesis" in html
    assert "Executive brief" in html
    assert "Evidence used" in html


def test_technicals_professional_sections():
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": "technicals",
        "overview": {},
        "technicals": {
            "source_status": "verified",
            "timeframes": {"1D": {"trend": {"label": "bullish"}, "momentum": {"rsi_14": 50}}},
        },
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "Oscillators" in html
    assert "Moving averages" in html
    assert "What this means" in html


def test_empty_states_include_command_chips():
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "PLTR", "data_loaded": True, "active_tab": "options_research",
        "overview": {},
        "options_research": {"source_status": "missing", "message": "not loaded",
            "load_command": "python main.py options-research --ticker PLTR --min-dte 90 --max-dte 180"},
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "cmd-chip" in html
    assert "options-research" in html


def test_no_raw_json_in_main_ui(client):
    resp = client.get("/research/ticker/AMD")
    text = resp.text
    assert '{"source_status"' not in text
    assert "Traceback" not in text


def test_no_forbidden_language(client):
    for route in ("/research", "/research/ticker/AMD"):
        text = client.get(route).text.lower()
        for phrase in FORBIDDEN:
            assert phrase not in text


def test_screenshot_readiness_check_works():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    report = run_screenshot_readiness_check()
    assert report.get("readiness_label") in ("READY_FOR_SCREENSHOTS", "READY_WITH_WARNINGS", "NOT_READY")
    assert any(c.get("check", "").startswith("visual_") for c in report.get("checks", []))


@pytest.mark.parametrize("tab", TICKER_TABS)
def test_ticker_tabs_render(tab):
    from src.ui.ticker_research_page import render_ticker_research_page

    payload = {
        "ticker": "AMD", "data_loaded": True, "active_tab": tab,
        "overview": {"final_research_status": "Mixed / Research", "company_name": "AMD"},
        "company": {"source_status": "missing", "load_command": "python main.py company-research-packet --ticker AMD"},
        "technicals": {"source_status": "missing"},
        "patterns": {}, "strategy_backtest": {},
        "risk_plan": {"source_status": "missing", "load_command": "python main.py build-risk-plan --ticker AMD"},
        "options_research": {"source_status": "missing", "load_command": "python main.py options-research --ticker AMD"},
        "confluence": {"source_status": "missing"},
        "news_catalysts": {"items": []},
        "earnings_intel": {"source_status": "missing"},
        "analysts": {"source_status": "missing"},
        "ai_thesis": {"source_status": "missing"},
        "journal": {"entries": []},
        "chart": {"status": "missing"},
    }
    html = render_ticker_research_page(payload)
    assert "AMD" in html
    assert "Traceback" not in html
