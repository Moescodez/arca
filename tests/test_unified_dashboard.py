"""Tests for unified single-page /research dashboard."""

from __future__ import annotations

import pytest

PANEL_IDS = (
    "panel-markets",
    "panel-pulse",
    "panel-assistant",
    "panel-supervisor",
    "panel-journal",
)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app)


def test_research_returns_all_panel_ids(client):
    resp = client.get("/research?tab=markets")
    assert resp.status_code == 200
    for panel_id in PANEL_IDS:
        assert panel_id in resp.text


def test_research_includes_tab_switcher(client):
    resp = client.get("/research?tab=markets")
    assert "function switchTab" in resp.text
    assert 'id="tab-link-markets"' in resp.text
    assert 'id="tab-link-pulse"' in resp.text
    assert "tab-panel" in resp.text
    assert ".hidden" in resp.text or "hidden" in resp.text


def test_research_markets_panel_visible_by_default(client):
    resp = client.get("/research?tab=markets")
    assert 'id="panel-markets" class="tab-panel"' in resp.text or 'id="panel-markets" class="tab-panel ' in resp.text
    assert "heroSection" in resp.text
    assert "researchTable" in resp.text


def test_research_tab_query_param(client):
    resp = client.get("/research?tab=assistant")
    assert resp.status_code == 200
    assert "Ask ARCA" in resp.text
    assert "assistant-query-box" in resp.text


def test_legacy_routes_redirect_to_unified(client):
    for path, fragment in (
        ("/research/assistant", "tab=assistant"),
        ("/research/market-pulse", "tab=pulse"),
        ("/research/supervisor", "tab=supervisor"),
        ("/research/journal", "tab=journal"),
    ):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 302
        assert fragment in resp.headers.get("location", "")


def test_ticker_terminal_stays_separate(client):
    resp = client.get("/research/ticker/AMD")
    assert resp.status_code == 200
    assert "AMD" in resp.text
    for panel_id in PANEL_IDS:
        assert panel_id not in resp.text
