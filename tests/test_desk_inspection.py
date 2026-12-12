"""Desk inspection — rules-only analyst desk validation."""

from __future__ import annotations

from unittest.mock import patch

from src.research.analyst_inspection import DESK_KEYS, inspect_ticker_desks, inspect_universe_desks
from src.ui.desk_inspection_panel import render_desk_inspection_card, render_supervisor_desk_summary


def _full_record():
    return {
        "ticker": "AMD",
        "risk_plan": {
            "target_price": 110.0,
            "invalidation_price": 95.0,
            "risk_label": "OK",
        },
        "analyst_reports": {
            "fundamentals": {"foundation_label": "Solid", "fundamentals_summary": "Strong semi fundamentals."},
            "technical": {"technical_grade": "A", "technical_bias": "long", "technical_summary": "Bullish."},
            "backtest": {"backtest_edge_label": "DEVELOPING", "sample_size": 20},
        },
    }


class TestDeskInspection:
    def test_inspect_scores_all_desks(self):
        rec = _full_record()
        with patch("src.research.analyst_inspection.load_artifact") as load:
            load.side_effect = lambda sym, name: {
                "patterns.json": {"patterns": [{"name": "flag"}]},
                "news.json": {"items": [{"title": "a"}, {"title": "b"}, {"title": "c"}]},
            }.get(name)
            payload = inspect_ticker_desks(rec)

        assert len(payload["desks"]) == len(DESK_KEYS)
        assert payload["mode"] == "rules_only"
        assert payload["research_only"] is True
        assert payload["present_count"] >= 4

    def test_missing_desk_has_fix_command(self):
        rec = {"ticker": "ZZZZ", "analyst_reports": {}, "risk_plan": {}}
        with patch("src.research.analyst_inspection.load_artifact", return_value=None):
            payload = inspect_ticker_desks(rec)
        assert payload["missing_count"] >= 3
        assert any("refresh-fundamentals" in a["command"] for a in payload["missing_actions"])

    def test_ui_renders_desk_card(self):
        rec = _full_record()
        with patch("src.research.analyst_inspection.load_artifact") as load:
            load.side_effect = lambda sym, name: {
                "patterns.json": {"patterns": [{"name": "triangle"}]},
                "news.json": {"items": [{"title": "x"}] * 3},
            }.get(name)
            payload = inspect_ticker_desks(rec)
        html = render_desk_inspection_card(payload)
        assert "Desk Inspection" in html
        assert "Fundamentals" in html
        assert "badge" in html
        assert "data-desk-detail" in html
        assert "deskDetailModal" in html

    def test_supervisor_summary_renders(self):
        summary = {
            "tickers": [
                {"ticker": "AMD", "overall_status": "partial", "present_count": 4, "top_gap": "news"},
            ],
            "complete_count": 0,
            "incomplete_count": 1,
            "next_command": "python main.py desk-inspection --universe core_watchlist",
        }
        html = render_supervisor_desk_summary(summary)
        assert "AMD" in html
        assert "Desk Inspection" in html

    def test_universe_inspection_structure(self):
        with patch("src.research.analyst_inspection.resolve_universe_tickers", return_value=["AMD"]):
            with patch("src.app.ticker_terminal.load_ticker_record", return_value=_full_record()):
                with patch("src.research.analyst_inspection.load_artifact") as load:
                    load.side_effect = lambda sym, name: {
                        "patterns.json": {"patterns": [{}]},
                        "news.json": {"items": [{}, {}, {}]},
                    }.get(name)
                    payload = inspect_universe_desks("core_watchlist")
        assert payload["ticker_count"] == 1
        assert payload["tickers"][0]["ticker"] == "AMD"
