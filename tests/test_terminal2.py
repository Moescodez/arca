"""TERMINAL-2 — chart, manual patterns, news impact, universe, dashboard tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd
from fastapi.testclient import TestClient

from src.app.ticker_terminal import assert_research_language, build_ticker_page_payload
from src.research.manual_patterns import MANUAL_LABEL, add_manual_pattern_from_args, list_manual_patterns
from src.research.news_impact import run_news_impact_report, score_news_item
from src.research.universe_manager import universe_scan
from src.research.ticker_data import resolve_universe_tickers
from src.ui.ticker_chart import build_ticker_chart
from src.ui.ticker_research_page import render_ticker_research_page


def _sample_record(**overrides):
    rec = {
        "ticker": "AMD",
        "current_price": 130.0,
        "key_levels": {"support": [125.0], "resistance": [140.0]},
        "risk_plan": {"target_price": 145.0, "invalidation_price": 118.0},
        "latest_news": [{"headline": "AMD data center growth", "source": "Reuters", "sentiment": "positive"}],
        "analyst_reports": {"fundamentals": {"fundamentals_summary": "Semi leader"}},
    }
    rec.update(overrides)
    return rec


class TestTickerChart:
    def test_chart_fallback_when_ohlcv_missing(self):
        with patch("src.data_fetchers.ohlcv_cache.fetch_with_cache", return_value=(None, {})):
            result = build_ticker_chart("AMD")
        assert result["status"] == "missing"
        assert "Chart data not loaded" in result["message"]
        assert "chart-refresh" in result["refresh_command"]
        assert "--timeframe" in result["refresh_command"]

    def test_chart_renders_with_dataframe(self):
        idx = pd.date_range("2026-01-01", periods=30, freq="D")
        df = pd.DataFrame(
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.5, "Volume": 1e6},
            index=idx,
        )
        result = build_ticker_chart("AMD", df=df, levels={"target": 110, "invalidation": 95})
        assert result["status"] == "ok"
        assert "chart_html" in result
        assert "plotly" in result["chart_html"].lower()
        from src.ui.ticker_chart import PLOTLY_LIGHT_MARKER

        assert PLOTLY_LIGHT_MARKER in result["chart_html"]
        assert "plotly_white" not in result["chart_html"]  # template applied at render time

    def test_ticker_page_includes_chart_key(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()), patch(
            "src.ui.ticker_chart.build_ticker_chart",
            return_value={"status": "ok", "chart_html": "<div>chart</div>"},
        ):
            payload = build_ticker_page_payload("AMD")
        assert "chart" in payload

    def test_ticker_route_renders_chart_fallback(self):
        with patch("src.app.ticker_terminal.build_ticker_page_payload") as mock:
            mock.return_value = {
                "ticker": "AMD",
                "data_loaded": True,
                "active_tab": "overview",
                "overview": {"final_research_status": "Watchlist", "current_price": 130},
                "chart": {"status": "missing", "message": "Chart data not loaded", "refresh_command": "python main.py chart-refresh --ticker AMD --timeframe 1D"},
                "company": {},
                "technicals": {},
                "patterns": {},
                "strategy_backtest": {},
                "risk_plan": {},
                "news_catalysts": {},
                "earnings_intel": {},
                "analysts": {},
                "ai_thesis": {},
                "journal": {},
            }
            from src.webhook_server import app

            resp = TestClient(app).get("/research/ticker/AMD")
            assert resp.status_code == 200
            assert "Chart" in resp.text
            assert "Research-only" in resp.text


class TestManualPatterns:
    def test_pattern_add_list_validate(self, tmp_path, monkeypatch):
        monkeypatch.setattr("src.research.ticker_data.COMPANIES_ROOT", tmp_path / "companies")
        entry = add_manual_pattern_from_args(
            "AMD",
            pattern_type="falling_wedge",
            timeframe="1D",
            start_date="2026-05-01",
            end_date="2026-06-15",
            confirmation=130.0,
            invalidation=118.0,
            notes="Manual test",
        )
        assert entry["source"] == "manual"
        assert entry["label"] == MANUAL_LABEL
        listed = list_manual_patterns("AMD")
        assert len(listed["patterns"]) == 1

    def test_manual_patterns_in_payload(self, tmp_path, monkeypatch):
        monkeypatch.setattr("src.research.ticker_data.COMPANIES_ROOT", tmp_path / "companies")
        add_manual_pattern_from_args("AMD", pattern_type="bull_flag", timeframe="1D")
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()), patch(
            "src.data_fetchers.ohlcv_cache.fetch_with_cache", return_value=(None, {})
        ):
            payload = build_ticker_page_payload("AMD")
        manual = (payload.get("patterns") or {}).get("manual_patterns") or []
        assert len(manual) == 1
        assert manual[0].get("label") == MANUAL_LABEL


class TestNewsImpact:
    def test_missing_news_safe(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=None):
            report = run_news_impact_report("ZZZZ")
        assert report["item_count"] >= 1
        assert report["items"][0].get("manual_review_required") is True

    def test_score_no_hallucination_without_data(self):
        scored = score_news_item({})
        assert scored["impact_score"] == 0
        assert "insufficient" in scored["explanation"].lower()


class TestUniverse:
    def test_safe_scan_respects_batch_limit(self, monkeypatch):
        tickers = resolve_universe_tickers("core_watchlist")
        monkeypatch.setattr(
            "src.app.ticker_terminal.refresh_ticker_safe",
            lambda sym: {"summary": "ok"},
        )
        with patch("src.research.universe_manager.time.sleep"):
            result = universe_scan("core_watchlist", safe=True)
        batch_max = 25
        assert result["tickers_scanned"] <= batch_max


class TestDashboardLinks:
    def test_dashboard_html_uses_ticker_route(self):
        from src.ui.research_dashboard_v2 import render_research_dashboard_page

        html = render_research_dashboard_page()
        assert "/research/ticker/" in html
        assert "<form onsubmit=" in html
        assert "globalTickerSearch" not in html

    def test_no_forbidden_trading_language(self):
        payload = {
            "ticker": "AMD",
            "data_loaded": True,
            "active_tab": "overview",
            "overview": {"final_research_status": "Watchlist", "current_price": 130, "plain_english_summary": "Research summary."},
            "chart": {"status": "missing", "message": "Chart data not loaded"},
            "company": {},
            "technicals": {},
            "patterns": {},
            "strategy_backtest": {},
            "risk_plan": {},
            "news_catalysts": {"items": []},
            "earnings_intel": {},
            "analysts": {},
            "ai_thesis": {},
            "journal": {},
        }
        html = render_ticker_research_page(payload)
        assert assert_research_language(html)
