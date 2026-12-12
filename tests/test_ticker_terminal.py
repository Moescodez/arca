"""FULL TERMINAL — ticker research terminal tests."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from src.app.ticker_terminal import (
    assert_research_language,
    build_ticker_page_payload,
)
from src.research.pattern_validity import assess_pattern_validity, STATUS_INVALIDATED
from src.research.strategy_match_engine import evaluate_strategy_match
from src.research.ticker_data import list_universes, resolve_universe_tickers
from src.research.manual_patterns import add_manual_pattern, list_manual_patterns
from src.ui.ticker_research_page import render_ticker_research_page


def _sample_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "A",
        "data_status": "OK",
        "trade_allowed": False,
        "trade_bias": "long",
        "current_price": 100.0,
        "historical_dependability_label": "DEVELOPING",
        "historical_sample_size": 20,
        "research_classification": "Needs More Confirmation",
        "risk_plan": {
            "target_price": 110.0,
            "invalidation_price": 95.0,
            "estimated_rr": 2.0,
            "risk_label": "GOOD_RISK",
            "risk_plan_type": "watchlist_only",
            "target_source": "resistance",
            "invalidation_source": "support",
        },
        "analyst_reports": {
            "fundamentals": {
                "fundamentals_summary": "Semiconductor leader with AI exposure.",
                "analyst_price_target": 120.0,
            },
            "technical": {"technical_bias": "long", "technical_summary": "Bullish structure"},
            "backtest": {"backtest_edge_label": "DEVELOPING", "sample_size": 20, "historical_win_rate": 0.55},
        },
    }
    rec.update(overrides)
    return rec


class TestTickerTerminal:
    def test_universe_list_has_core_watchlist(self):
        keys = [u["key"] for u in list_universes()]
        assert "core_watchlist" in keys
        assert "PLTR" in resolve_universe_tickers("core_watchlist")

    def test_strategy_match_returns_score(self):
        result = evaluate_strategy_match(_sample_record())
        assert 0 <= result["strategy_match_score"] <= 100
        assert result["strategy_confidence"] in ("STRONG_MATCH", "MODERATE_MATCH", "WEAK_MATCH", "NO_MATCH")

    def test_pattern_validity_invalidation(self):
        p = {
            "pattern_name": "bull_flag",
            "direction": "bullish",
            "timeframe": "1D",
            "invalidation_candidate": 98.0,
            "detected_at": "2026-06-01T00:00:00+00:00",
            "confidence": 0.7,
        }
        out = assess_pattern_validity(p, current_price=95.0)
        assert out["status"] == STATUS_INVALIDATED

    def test_analyst_target_not_system_target(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            payload = build_ticker_page_payload("AMD")
        analysts = payload.get("analysts") or {}
        assert analysts.get("analyst_target_not_system_target") is True
        assert analysts.get("system_view", {}).get("target") == 110.0

    def test_missing_ticker_safe_payload(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=None):
            payload = build_ticker_page_payload("ZZZZ")
        assert payload.get("data_loaded") is False

    def test_ticker_page_route_loads(self):
        with patch("src.app.ticker_terminal.build_ticker_page_payload") as mock:
            mock.return_value = {
                "ticker": "AMD",
                "data_loaded": True,
                "active_tab": "overview",
                "overview": {"final_research_status": "Watchlist Candidate", "current_price": 100},
                "tabs": ["overview"],
            }
            from src.webhook_server import app

            client = TestClient(app)
            resp = client.get("/research/ticker/AMD")
            assert resp.status_code == 200
            assert "AMD" in resp.text

    def test_risk_plan_tab_fields(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            payload = build_ticker_page_payload("AMD")
        rp = payload.get("risk_plan") or {}
        assert rp.get("target") == 110.0
        assert rp.get("invalidation") == 95.0
        assert "Research Entry Zone" in str(rp.get("research_entry_zone", {}).get("label", ""))

    def test_render_no_forbidden_language(self):
        payload = {
            "ticker": "AMD",
            "data_loaded": True,
            "active_tab": "overview",
            "overview": {
                "final_research_status": "Watchlist Candidate",
                "current_price": 100,
                "plain_english_summary": "Structure-based research summary for manual review.",
            },
            "company": {},
            "technicals": {},
            "patterns": {},
            "strategy_backtest": {},
        "risk_plan": {},
        "options_research": {},
        "confluence": {},
        "news_catalysts": {},
            "earnings_intel": {},
            "analysts": {},
            "ai_thesis": {},
            "journal": {},
        }
        html = render_ticker_research_page(payload)
        assert assert_research_language(html)

    def test_manual_pattern_save_load(self, tmp_path, monkeypatch):
        monkeypatch.setattr("src.research.ticker_data.COMPANIES_ROOT", tmp_path / "companies")
        add_manual_pattern("TEST", {"pattern_name": "bull_flag", "timeframe": "1D"})
        data = list_manual_patterns("TEST")
        assert len(data["patterns"]) == 1

    def test_news_item_thesis_impact_field(self):
        rec = _sample_record(
            latest_news=[
                {"headline": "AMD wins contract", "source": "mock", "thesis_impact": "fundamentals — positive catalyst"}
            ]
        )
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=rec):
            payload = build_ticker_page_payload("AMD")
        items = (payload.get("news_catalysts") or {}).get("items") or []
        assert items and items[0].get("impact_label")
        assert "impact_score" in items[0]
