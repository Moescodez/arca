"""TERMINAL-5 — deployment hardening tests."""

from __future__ import annotations

import io
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.app.env_check import run_env_check
from src.app.demo_mode import run_demo_mode
from src.app.server_check import run_launch_check, run_route_audit, run_server_check, verify_app_imports
from src.ui.ticker_research_page import render_ticker_research_page

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_UI_PHRASES = (
    "buy now",
    "sell now",
    "trade now",
    "place order",
    "execute trade",
)

ALL_TABS = (
    "overview",
    "company",
    "technicals",
    "patterns",
    "strategy_backtest",
    "risk_plan",
    "options_research",
    "confluence",
    "news_catalysts",
    "earnings_intel",
    "analysts",
    "ai_thesis",
    "journal",
)


def _empty_payload(ticker: str = "AMD", tab: str = "overview") -> dict:
    sym = ticker.upper()
    return {
        "ticker": sym,
        "active_tab": tab,
        "data_loaded": True,
        "overview": {},
        "company": {"source_status": "missing", "message": "No company data", "load_command": f"python main.py ticker-refresh --ticker {sym} --safe"},
        "technicals": {"source_status": "missing", "message": "Technicals cache missing."},
        "patterns": {"patterns": [], "load_command": f"python main.py ticker-patterns --ticker {sym}"},
        "strategy_backtest": {},
        "risk_plan": {"source_status": "missing", "message": "Risk plan missing", "load_command": f"python main.py ticker-risk-plan --ticker {sym}"},
        "options_research": {
            "source_status": "missing",
            "message": "Options data not loaded.",
            "load_command": f"python main.py options-research --ticker {sym} --min-dte 90 --max-dte 180",
        },
        "confluence": {"source_status": "missing", "refresh_command": f"python main.py confluence-report --tickers {sym}"},
        "news_catalysts": {"items": [], "load_command": f"python main.py ticker-news --ticker {sym}"},
        "earnings_intel": {"source_status": "missing", "message": "Earnings intelligence unavailable.", "load_command": f"python main.py earnings-intelligence-run --ticker {sym} --safe"},
        "analysts": {"source_status": "missing", "message": "Analyst data missing"},
        "ai_thesis": {"source_status": "missing", "load_command": f"python main.py ai-research-evaluate --ticker {sym}"},
        "journal": {"entries": [], "load_command": "python main.py journal-list"},
        "chart": {"status": "missing", "message": "Chart not loaded"},
    }


class TestEnvCheck:
    def test_env_check_does_not_print_secrets(self):
        buf = io.StringIO()
        with patch.dict("os.environ", {"FINNHUB_API_KEY": "super-secret-key-12345"}, clear=False):
            with redirect_stdout(buf):
                report = run_env_check()
        out = buf.getvalue()
        assert "super-secret-key" not in out
        assert report.get("secrets_printed") is False
        for c in report.get("checks") or []:
            assert "super-secret-key" not in str(c)

    def test_env_check_returns_status(self):
        report = run_env_check()
        assert report.get("overall_status") in ("OK", "WARNING", "FAIL")


class TestServerCheck:
    def test_server_check_imports_app(self):
        result = verify_app_imports()
        assert result["status"] == "PASS"

    def test_route_audit_returns_routes(self):
        report = run_route_audit()
        assert report.get("overall_status") in ("PASS", "WARNING", "FAIL")
        routes = [r["route"] for r in report.get("routes") or []]
        assert "/research" in routes
        assert "/research/ticker/QQQ" in routes

    def test_server_check_overall(self):
        report = run_server_check()
        assert report.get("overall_status") in ("PASS", "WARNING", "FAIL")


class TestLaunchCheck:
    def test_launch_check_no_heavy_scans(self):
        report = run_launch_check()
        assert report.get("heavy_scans_run") is False
        assert "launch_ready" in report


class TestTickerPageEmpty:
    def test_amd_renders_with_missing_data(self):
        html = render_ticker_research_page(_empty_payload("AMD"))
        assert "AMD" in html
        assert "Traceback" not in html
        assert "Research-only" in html

    @pytest.mark.parametrize("tab", ALL_TABS)
    def test_all_tabs_render_empty(self, tab):
        html = render_ticker_research_page(_empty_payload("AMD", tab=tab))
        assert "AMD" in html
        assert "Traceback" not in html
        assert "<!DOCTYPE html>" in html


class TestDemoMode:
    def test_demo_mode_generates_report(self, tmp_path):
        with patch("src.app.demo_mode.REPORTS", tmp_path):
            report = run_demo_mode(safe=True)
        assert report.get("demo_label") in ("READY", "PARTIAL", "NOT_READY")
        paths = report.get("report_paths") or {}
        assert paths.get("json")
        assert Path(paths["json"]).exists()


class TestDocs:
    @pytest.mark.parametrize(
        "rel",
        [
            "docs/PORTFOLIO_DEMO.md",
            "docs/LOCAL_RUNBOOK.md",
            "docs/DEPLOYMENT_PLAN.md",
            "docs/SCREENSHOT_GUIDE.md",
            "README.md",
        ],
    )
    def test_docs_exist(self, rel):
        assert (ROOT / rel).exists()

    def test_no_forbidden_language_in_readme(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8").lower()
        # Allow negated safety statements (e.g. "does not place orders")
        for phrase in FORBIDDEN_UI_PHRASES:
            if phrase == "place order":
                assert "place order" not in text.replace("does not place orders", "")
            else:
                assert phrase not in text


class TestGitSafety:
    def test_env_and_data_not_staged(self):
        r = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        staged = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        for bad in staged:
            assert bad != ".env"
            assert not bad.startswith("data/")
            assert not bad.startswith(".cache/")
            assert not bad.startswith("logs/learning/")


class TestResearchRoute:
    def test_non_qqq_ticker_served_directly(self):
        from src.webhook_server import app

        client = TestClient(app)
        resp = client.get("/research/ticker/AMD", follow_redirects=False)
        assert resp.status_code == 200
        assert "AMD" in resp.text
        assert resp.headers.get("location") != "/research/ticker/QQQ"

    def test_qqq_ticker_route_200(self):
        from src.webhook_server import app

        client = TestClient(app)
        resp = client.get("/research/ticker/QQQ")
        assert resp.status_code == 200
        assert "Traceback" not in resp.text
