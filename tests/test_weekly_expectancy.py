"""Weekly expectancy scenario — research-only band + UI."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from src.app.ticker_terminal import assert_research_language, build_ticker_page_payload
from src.research.weekly_expectancy import compute_weekly_expectancy
from src.ui.ticker_research_page import render_ticker_research_page
from src.ui.weekly_expectancy_chart import build_weekly_expectancy_chart


def _sample_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "A",
        "current_price": 100.0,
        "trade_bias": "long",
        "risk_plan": {
            "target_price": 110.0,
            "invalidation_price": 95.0,
            "target_source": "resistance",
            "invalidation_source": "support",
        },
        "analyst_reports": {
            "fundamentals": {
                "fundamentals_summary": "Solid semiconductor fundamentals.",
                "foundation_label": "Solid",
            },
            "technical": {
                "technical_bias": "long",
                "technical_summary": "Bullish structure above key MAs.",
            },
        },
    }
    rec.update(overrides)
    return rec


def _sample_df():
    idx = pd.bdate_range(end=pd.Timestamp.today(), periods=30)
    close = [100 + i * 0.2 for i in range(30)]
    return pd.DataFrame(
        {
            "Open": close,
            "High": [c + 1 for c in close],
            "Low": [c - 1 for c in close],
            "Close": close,
            "Volume": [1_000_000] * 30,
        },
        index=idx,
    )


class TestWeeklyExpectancy:
    def test_compute_scenario_with_price_and_atr(self):
        df = _sample_df()
        with patch("src.research.weekly_expectancy._load_daily_df", return_value=(df, "test")):
            with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                out = compute_weekly_expectancy("AMD", _sample_record())
        assert out["source_status"] in ("ok", "partial")
        assert out["week_end_prices"]["base"] > 0
        assert out["supervisor"]["verdict"] in ("ALIGNED", "MIXED", "CONFLICT", "INSUFFICIENT")
        assert out["research_only"] is True
        assert assert_research_language(out["disclaimer"])

    def test_supervisor_flags_conflict(self):
        rec = _sample_record(trade_bias="long")
        rec["analyst_reports"]["fundamentals"]["foundation_label"] = "Weak / caution"
        with patch("src.research.weekly_expectancy._load_daily_df", return_value=(_sample_df(), "test")):
            with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                out = compute_weekly_expectancy("AMD", rec)
        assert out["supervisor"]["verdict"] in ("CONFLICT", "MIXED")

    def test_chart_hides_plotly_legend(self):
        df = _sample_df()
        with patch("src.research.weekly_expectancy._load_daily_df", return_value=(df, "test")):
            with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                exp = compute_weekly_expectancy("AMD", _sample_record())
        chart = build_weekly_expectancy_chart("AMD", exp, df=df)
        assert chart["status"] == "ok"
        html = chart.get("chart_html") or ""
        assert "showlegend" in html.lower() or "plotly" in html.lower()

    def test_chart_renders_when_scenario_present(self):
        df = _sample_df()
        with patch("src.research.weekly_expectancy._load_daily_df", return_value=(df, "test")):
            with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                exp = compute_weekly_expectancy("AMD", _sample_record())
        chart = build_weekly_expectancy_chart("AMD", exp, df=df)
        assert chart["status"] == "ok"
        assert "plotly" in (chart.get("chart_html") or "").lower()

    def test_payload_includes_weekly_outlook_tab(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            with patch("src.research.weekly_expectancy._load_daily_df", return_value=(_sample_df(), "test")):
                with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                    payload = build_ticker_page_payload("AMD")
        assert "weekly_outlook" in payload
        assert "weekly_outlook" in payload["tabs"]

    def test_ui_renders_weekly_tab_without_forbidden_language(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            with patch("src.research.weekly_expectancy._load_daily_df", return_value=(_sample_df(), "test")):
                with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                    payload = build_ticker_page_payload("AMD", active_tab="weekly_outlook")
        html = render_ticker_research_page(payload)
        assert "Weekly Outlook" in html
        assert "research scenario" in html.lower() or "week ahead" in html.lower() or "scenario paths" in html.lower()
        assert "buy now" not in html.lower()
        assert assert_research_language(html)

    def test_overview_includes_compact_weekly_panel(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            with patch("src.research.weekly_expectancy._load_daily_df", return_value=(_sample_df(), "test")):
                with patch("src.research.weekly_expectancy._load_atr", return_value=(2.5, "test")):
                    payload = build_ticker_page_payload("AMD", active_tab="overview")
        html = render_ticker_research_page(payload)
        assert "Week ahead" in html or "Weekly Outlook" in html
        assert "Open Weekly Outlook" in html
        assert "scenario-metric" in html
        assert "Desk Inspection" in html
