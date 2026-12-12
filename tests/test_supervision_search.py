"""Tests for global ticker search, system operations status, and supervision hierarchy."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.supervisor.bob_audit import run_bob_audit
from src.supervisor.supervision_hierarchy import build_supervision_hierarchy
from src.supervisor.system_status import (
    check_alerts_dispatcher,
    check_indicators_engine,
    check_persistent_storage,
    run_system_operations_status,
)
from src.ui.thesisiq_theme import app_nav, app_nav_spa, ticker_search_form


class TestTickerSearchForm:
    def test_form_uses_onsubmit_not_global_id(self):
        html = ticker_search_form()
        assert "onsubmit=" in html
        assert "/research/ticker/" in html
        assert "globalTickerSearch" not in html
        assert 'id="search-input"' not in html
        assert "querySelector('input')" in html

    def test_app_nav_wraps_search_in_form(self):
        html = app_nav("research")
        assert "<form onsubmit=" in html
        assert "globalTickerSearch" not in html

    def test_app_nav_spa_wraps_search_in_form(self):
        html = app_nav_spa("markets")
        assert "<form onsubmit=" in html
        assert "globalTickerSearch" not in html

    def test_unified_dashboard_has_no_global_search_js(self):
        from src.ui.research_dashboard_v2 import render_markets_panel_scripts

        scripts = render_markets_panel_scripts(spa=True)
        assert "globalTickerSearch" not in scripts


class TestSystemOperationsStatus:
    def test_indicators_engine_ok(self):
        result = check_indicators_engine()
        assert result["status"] == "ok"
        assert result["name"] == "Technical Indicators Engine"

    def test_persistent_storage_ok(self, tmp_path: Path):
        with patch("src.supervisor.system_status._resolve_data_root", return_value=(tmp_path, "test")):
            result = check_persistent_storage()
        assert result["status"] == "ok"

    def test_alerts_unconfigured_without_env(self, monkeypatch):
        monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        result = check_alerts_dispatcher()
        assert result["status"] == "unconfigured"
        assert result["why"]
        assert result["fix"]

    def test_run_status_offline_skips_yfinance(self):
        report = run_system_operations_status(live_market_check=False)
        assert report["overall"] in ("ok", "warn", "fail")
        names = [c["name"] for c in report["checks"]]
        assert "Market Data Connection" in names
        assert "Technical Indicators Engine" in names
        assert "SSD Storage / Persistent Volume" in names
        assert "Alerts Dispatcher" in names


class TestSupervisionHierarchy:
    def test_nvda_missing_unified_state_warns_tech_manager(self):
        bob_audit = [
            {
                "ticker": "NVDA",
                "missing_fields": ["unified_state.json"],
                "diagnostic": "NVDA has a company workspace but no unified_state.json.",
                "prescription": "python main.py research-ticker --ticker NVDA",
            }
        ]
        hierarchy = build_supervision_hierarchy(bob_audit)
        tech = next(m for m in hierarchy["managers"] if m["id"] == "tech_sector")
        assert tech["status"] == "warn"
        nvda_row = next(r for r in tech["tickers"] if r["ticker"] == "NVDA")
        assert nvda_row["status"] == "warn"
        assert "NVDA calculations incomplete" in nvda_row["message"]
        assert hierarchy["bob"]["status"] == "warn"
        assert hierarchy["bob"]["gap_count"] == 1

    def test_bob_audit_detects_missing_unified_state(self, tmp_path: Path):
        nvda_dir = tmp_path / "NVDA"
        nvda_dir.mkdir()
        (nvda_dir / "analyst_evaluations.json").write_text(json.dumps({"ticker": "NVDA"}), encoding="utf-8")
        with patch("src.supervisor.bob_audit.COMPANIES_ROOT", tmp_path):
            results = run_bob_audit(tickers=["NVDA"])
        assert len(results) == 1
        assert "unified_state.json" in results[0]["missing_fields"]


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app)


def test_research_supervisor_tab_includes_ops_and_hierarchy(client):
    with patch("src.app.research_dashboard._load_supervisor_panel") as load_panel:
        load_panel.return_value = {
            "available": True,
            "state": {
                "system_health": {"overall": "OK"},
                "system_usable_today": True,
                "dashboard_readiness": {},
                "latest_blockers": [],
                "top5_status": {},
            },
            "roadmap": {},
            "action_plan": {"do_now": [], "do_next": []},
            "action_queue": [],
            "decision_log": [],
            "upgrade_proposals": [],
            "desk_inspection_summary": {},
            "system_operations": run_system_operations_status(live_market_check=False),
            "supervision_hierarchy": build_supervision_hierarchy(
                [
                    {
                        "ticker": "NVDA",
                        "missing_fields": ["unified_state.json"],
                        "diagnostic": "NVDA missing unified_state.json",
                        "prescription": "python main.py research-ticker --ticker NVDA",
                    }
                ]
            ),
            "bob_audit": [
                {
                    "ticker": "NVDA",
                    "missing_fields": ["unified_state.json"],
                    "diagnostic": "NVDA missing unified_state.json",
                    "prescription": "python main.py research-ticker --ticker NVDA",
                }
            ],
        }
        resp = client.get("/research?tab=supervisor")
    assert resp.status_code == 200
    text = resp.text
    assert "Supervisor" in text
    assert "Manual review required" in text
    assert "Research-only" in text


def test_ticker_page_search_form(client):
    resp = client.get("/research/ticker/QQQ")
    assert resp.status_code == 200
    assert "<form onsubmit=" in resp.text
    assert "globalTickerSearch" not in resp.text
    assert "/research/ticker/" in resp.text


def test_research_dashboard_search_form(client):
    resp = client.get("/research")
    assert resp.status_code == 200
    assert 'id="search"' in resp.text
    assert "globalTickerSearch" not in resp.text
