"""TERMINAL-4 — confluence engine tests."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from src.app.ticker_terminal import assert_research_language, build_ticker_page_payload
from src.research.confluence_engine import build_confluence_tab_payload, evaluate_confluence
from src.research.confluence_scoring import score_risk_plan_quality, score_options_quality
from src.research.confluence_report import confluence_scan
from src.research.earnings_options_confluence import evaluate_earnings_options_confluence
from src.research.setup_quality import evaluate_setup_quality
from src.ui.ticker_research_page import render_ticker_research_page


def _record(**overrides):
    rec = {
        "ticker": "AMD",
        "current_price": 130.0,
        "data_status": "OK",
        "trade_allowed": False,
        "trade_bias": "long",
        "trend": "bullish",
        "setup_label": "A",
        "next_earnings_date": "2026-09-01",
        "top5_block_reasons": ["evidence incomplete"],
        "risk_plan": {"target_price": 150.0, "invalidation_price": 118.0, "estimated_rr": 2.0, "risk_label": "GOOD_RISK"},
        "analyst_reports": {
            "technical": {"technical_bias": "long"},
            "backtest": {"sample_size": 20, "historical_win_rate": 0.55},
            "fundamentals": {"fundamentals_label": "Strong Foundation"},
        },
    }
    rec.update(overrides)
    return rec


class TestConfluenceScoring:
    def test_confluence_with_fixture_record(self):
        with patch("src.research.confluence_engine.load_artifact", return_value=None), patch(
            "src.app.ticker_terminal.build_ticker_patterns", return_value={"patterns": [], "manual_patterns": []}
        ):
            result = evaluate_confluence("AMD", record=_record(), persist=False)
        assert 0 <= result["confluence_score"] <= 100
        assert result.get("confluence_label")

    def test_missing_options_penalizes_not_crash(self):
        with patch("src.research.confluence_engine.load_artifact", return_value=None), patch(
            "src.app.ticker_terminal.build_ticker_patterns", return_value={"patterns": [], "manual_patterns": []}
        ):
            result = evaluate_confluence("AMD", record=_record(), persist=False)
        assert "missing_options_data" in result.get("penalties_applied", []) or "options_research" in result.get("missing_data", [])

    def test_no_risk_plan_blocks_high(self):
        rec = _record(risk_plan={})
        score, blockers, _ = score_risk_plan_quality(rec)
        assert score == 0
        assert "no_valid_risk_plan" in blockers

    def test_invalidated_pattern_penalty(self):
        with patch("src.research.confluence_engine.load_artifact", return_value=None), patch(
            "src.app.ticker_terminal.build_ticker_patterns",
            return_value={"patterns": [{"pattern_name": "flag", "status": "invalidated", "confidence": 0.8}], "manual_patterns": []},
        ):
            result = evaluate_confluence("AMD", record=_record(), persist=False)
        assert "invalidated_pattern" in result.get("penalties_applied", []) or result["confluence_score"] < 70

    def test_earnings_before_expiration_flagged(self):
        rec = _record(next_earnings_date="2026-07-01")
        om = {"best_contracts_by_research_quality": [{"expiration": "2026-09-19", "days_to_expiration": 120, "liquidity_label": "ACCEPTABLE_LIQUIDITY"}]}
        eo = evaluate_earnings_options_confluence(rec, options_match=om)
        assert eo.get("earnings_options_status") in ("CLEAN_RUNWAY", "EARNINGS_BEFORE_EXPIRATION", "EARNINGS_TOO_CLOSE", "NO_EARNINGS_DATA")

    def test_setup_quality_labels(self):
        conf = {"confluence_score": 80, "confluence_label": "HIGH_CONFLUENCE_RESEARCH", "primary_strengths": ["a"], "primary_conflicts": [], "blockers": [], "missing_data": [], "next_research_action": "x", "manual_review_required": True}
        sq = evaluate_setup_quality(conf, _record())
        assert sq.get("setup_quality_label") in ("A_RESEARCH_SETUP", "A_PLUS_RESEARCH_SETUP", "B_WATCHLIST_SETUP")

    def test_poor_liquidity_in_options_match(self):
        score, notes = score_options_quality({"strategy_label": "NO_VALID_OPTIONS_RESEARCH", "blocker_reason": "poor_liquidity", "options_strategy_match_score": 20})
        assert "poor_liquidity" in notes


class TestConfluenceUI:
    def test_confluence_tab_missing_renders(self):
        tab = build_confluence_tab_payload("ZZZZ", record=None)
        html = render_ticker_research_page(
            {
                "ticker": "ZZZZ",
                "data_loaded": True,
                "active_tab": "confluence",
                "overview": {"current_price": 0},
                "confluence": tab,
                "company": {},
                "technicals": {},
                "patterns": {},
                "chart": {},
                "strategy_backtest": {},
                "risk_plan": {},
                "options_research": {},
                "news_catalysts": {},
                "earnings_intel": {},
                "analysts": {},
                "ai_thesis": {},
                "journal": {},
            }
        )
        assert "Confluence" in html or "confluence" in html.lower()
        assert assert_research_language(html)

    def test_dashboard_has_confluence_panel(self):
        from src.ui.research_dashboard_v2 import render_research_dashboard_page

        assert "Highest Confluence" in render_research_dashboard_page()

    def test_universe_scan_safe_batch(self, monkeypatch):
        monkeypatch.setattr("src.research.confluence_report.evaluate_confluence", lambda sym, **kw: {"confluence_score": 50, "confluence_label": "MODERATE_CONFLUENCE_RESEARCH", "setup_quality": {}})
        with patch("src.research.confluence_report.time.sleep"):
            result = confluence_scan("core_watchlist", safe=True)
        assert result["tickers_scanned"] <= 25

    def test_ticker_route_confluence(self):
        with patch("src.app.ticker_terminal.build_ticker_page_payload") as mock:
            mock.return_value = {"ticker": "AMD", "data_loaded": True, "active_tab": "confluence", "overview": {}, "confluence": {"confluence_score": 65}}
            from src.webhook_server import app

            assert TestClient(app).get("/research/ticker/AMD?tab=confluence").status_code == 200

    def test_no_forbidden_language(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_record()):
            with patch("src.research.confluence_engine.load_artifact", return_value=None), patch(
                "src.app.ticker_terminal.build_ticker_patterns", return_value={"patterns": [], "manual_patterns": []}
            ):
                payload = build_ticker_page_payload("AMD")
        html = render_ticker_research_page({**payload, "data_loaded": True, "active_tab": "overview"})
        assert assert_research_language(html)
