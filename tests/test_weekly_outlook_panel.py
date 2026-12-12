"""Weekly Outlook panel — iOS-style UI tests."""

from __future__ import annotations

from src.ui.weekly_outlook_panel import render_weekly_outlook_panel


def _payload():
    return {
        "ticker": "AMD",
        "data_loaded": True,
        "weekly_outlook": {
            "source_status": "ok",
            "disclaimer": "Research scenario only.",
            "refresh_command": "python main.py weekly-expectancy --ticker AMD",
            "display": {
                "headline": "Technicals and fundamentals agree.",
                "subheadline": "5-session band from bullish structure.",
                "range_label": "-3.2% to +4.1%",
                "current_price_label": "$100.00",
                "scenarios": [
                    {"key": "bear", "label": "Bear band", "price": 96.8, "pct_label": "-3.2%", "tone": "block"},
                    {"key": "base", "label": "Base case", "price": 101.2, "pct_label": "+1.2%", "tone": "info"},
                    {"key": "bull", "label": "Bull band", "price": 104.1, "pct_label": "+4.1%", "tone": "ok"},
                ],
                "supervisor_bullets": ["Structure read: bullish"],
            },
            "supervisor": {
                "verdict": "ALIGNED",
                "confidence": "medium",
                "headline": "Technicals and fundamentals agree.",
                "bullets": ["Structure read: bullish"],
                "summary": "Weekly scenario supervisor (AMD)",
            },
            "evaluation": {
                "technical_summary": "Bullish structure",
                "fundamental_summary": "Solid fundamentals",
            },
            "chart": {"status": "ok", "chart_html": "<div class='plotly-graph-div'>chart</div>"},
            "inputs_used": {"atr_source": "test"},
        },
    }


class TestWeeklyOutlookPanel:
    def test_renders_hero_and_metrics(self):
        html = render_weekly_outlook_panel(_payload(), compact=False)
        assert "weekly-hero" in html
        assert "scenario-metric-bull" in html
        assert "Scenario paths" in html

    def test_compact_nav_link(self):
        html = render_weekly_outlook_panel(_payload(), compact=True)
        assert "weekly-nav-link" in html
        assert "Open Weekly Outlook" in html

    def test_supervisor_card_present(self):
        html = render_weekly_outlook_panel(_payload(), compact=False)
        assert "weekly-supervisor-card" in html
        assert "rules-first" in html
