"""Phase 11 — Apple-inspired light UI tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest

FORBIDDEN = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app)


def test_css_tv_dark_theme_loads(client):
    resp = client.get("/static/thesisiq.css")
    assert resp.status_code == 200
    text = resp.text
    assert "TradingView dark" in text or "Design System v5" in text
    assert "--tv-green" in text
    assert "--bg: #131722" in text
    assert "--surface:" in text


def test_app_shell_renders(client):
    resp = client.get("/research")
    assert resp.status_code == 200
    assert "global-nav" in resp.text
    assert "Markets" in resp.text or "ARCA" in resp.text
    assert "No brokerage connection" in resp.text
    assert "Rules-only AI" not in resp.text or "app-status" not in resp.text


def test_command_center_hero_renders(client):
    resp = client.get("/research")
    text = resp.text
    assert "Research workspace" in text
    assert "hero-banner" in text
    assert 'id="watchlist"' in text


def test_assistant_polished_query_ui(client):
    resp = client.get("/research/assistant", follow_redirects=True)
    text = resp.text
    assert "Ask ARCA" in text
    assert "assistant-query-box" in text or 'name="q"' in text
    for phrase in FORBIDDEN:
        assert phrase not in text.lower()


def test_ticker_profile_header_renders(client):
    resp = client.get("/research/ticker/AMD")
    text = resp.text
    assert "ticker-header" in text
    assert "profile-card" in text
    assert "AMD" in text


def test_technicals_segmented_control(client):
    resp = client.get("/research/ticker/AMD?tab=technicals&tf=1D")
    text = resp.text
    assert "Technical" in text
    assert "Research-only" in text


def test_ai_thesis_cards_render():
    from src.ui.ticker_research_page import render_ticker_research_page

    html = render_ticker_research_page(
        {
            "ticker": "AMD",
            "data_loaded": True,
            "active_tab": "ai_thesis",
            "overview": {},
            "ai_thesis": {
                "source_status": "verified",
                "evaluation_mode": "rules_only",
                "guardrail_status": "ok",
                "ai_research_brief": "Brief text",
                "bullish_thesis": "Bull",
                "bearish_thesis": "Bear",
                "evidence_used": ["technicals.json"],
            },
            "chart": {"status": "missing"},
        }
    )
    assert "Source-Grounded AI Thesis" in html
    assert "Rules-only mode" in html
    assert "aiThesisHero" in html
    assert "Brief text" in html


def test_empty_states_include_command_chips():
    from src.ui.thesisiq_theme import empty_state

    html = empty_state("Data missing", load_command="python main.py chart-refresh --ticker AMD --timeframe 1D")
    assert "cmd-chip" in html
    assert "empty-icon" in html


def test_no_debug_markers_on_routes(client):
    for route in ("/research", "/research/assistant", "/research/ticker/AMD"):
        text = client.get(route, follow_redirects=True).text.lower()
        assert "traceback" not in text
        assert "lorem ipsum" not in text
        assert "todo: fix" not in text


def test_screenshot_readiness_light_ui():
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    result = run_screenshot_readiness_check()
    label = result.get("readiness_label") or result.get("label")
    assert label and "READY" in label


def test_chart_tv_dark_styling_marker():
    import pandas as pd

    from src.ui.ticker_chart import PLOTLY_LIGHT_MARKER, build_ticker_chart, plotly_light_layout

    layout = plotly_light_layout()
    assert layout["template"] == "plotly_dark"
    assert layout["paper_bgcolor"] == "rgba(0,0,0,0)"
    assert layout["plot_bgcolor"] == "#131722"
    idx = pd.date_range("2026-01-01", periods=20, freq="D")
    df = pd.DataFrame(
        {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.5, "Volume": 1e6},
        index=idx,
    )
    result = build_ticker_chart("AMD", df=df, timeframe="1D")
    assert PLOTLY_LIGHT_MARKER in result["chart_html"]


def test_chart_fallback_polished_panel():
    from src.ui.ticker_research_page import _render_chart_panel

    html = _render_chart_panel(
        {
            "ticker": "AMD",
            "chart": {
                "status": "missing",
                "message": "Chart data not loaded",
                "refresh_command": "python main.py chart-refresh --ticker AMD --timeframe 1D",
            },
        }
    )
    assert "Chart data not loaded" in html
    assert "chart-refresh" in html
    assert "Manual refresh required" in html
    assert "Does not fabricate" in html


def test_supervisor_status_cards(client):
    stubs = {
        "deployment_label": "LAUNCH_READY",
        "env_check_status": "PASS",
        "server_check_status": "PASS",
        "route_audit_status": "PASS",
        "pr_readiness_note": "Run app-readiness-report for PR gate",
    }
    with patch("src.ui.supervisor_page._safe_app_status", return_value=stubs), patch(
        "src.ui.supervisor_page._safe_screenshot_readiness",
        return_value={"readiness_label": "READY_FOR_SCREENSHOTS"},
    ):
        resp = client.get("/research/supervisor", follow_redirects=True)
    assert resp.status_code == 200
    text = resp.text
    assert "ARCA Supervisor" in text
    assert "status-cards-row" in text
    assert "System Health" in text
    assert "Screenshot Readiness" in text
    assert "Deployment" in text


def test_supervisor_no_raw_json(client):
    with patch("src.ui.supervisor_page._safe_app_status", return_value={}), patch(
        "src.ui.supervisor_page._safe_screenshot_readiness",
        return_value={"readiness_label": "READY_FOR_SCREENSHOTS"},
    ):
        resp = client.get("/research/supervisor", follow_redirects=True)
    text = resp.text
    assert '{"' not in text
    assert "traceback" not in text.lower()
    for phrase in FORBIDDEN:
        assert phrase not in text.lower()


def test_technicals_route_chart_panel(client):
    resp = client.get("/research/ticker/AMD?tab=technicals&tf=1D")
    assert resp.status_code == 200
    text = resp.text
    assert "tf-selector" in text
    assert "Chart data not loaded" in text or "chart-panel" in text
