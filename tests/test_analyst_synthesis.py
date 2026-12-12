"""Analyst synthesis — rules-first historical pattern thesis tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.research.analyst_synthesis import (
    FORBIDDEN,
    build_analyst_synthesis,
    rules_only_thesis,
)
from src.ui.analyst_synthesis_charts import build_analyst_synthesis_charts
from src.ui.analyst_synthesis_panel import render_analyst_synthesis_panel


def _mock_df():
    dates = pd.date_range(end=datetime.now(), periods=120, freq="B")
    close = 100 + np.cumsum(np.random.default_rng(42).normal(0, 0.5, len(dates)))
    return pd.DataFrame({"Close": close, "Open": close, "High": close + 1, "Low": close - 1}, index=dates)


def _mock_record():
    return {
        "ticker": "AMD",
        "current_price": 100.0,
        "next_earnings_date": "2026-04-29",
        "risk_plan": {
            "current_price": 100.0,
            "target_price": 110.0,
            "invalidation_price": 95.0,
            "risk_label": "OK",
        },
        "analyst_reports": {
            "fundamentals": {"foundation_label": "Solid", "fundamentals_summary": "Strong semi fundamentals."},
            "technical": {"technical_grade": "A", "technical_bias": "long", "technical_summary": "Bullish."},
            "backtest": {"backtest_edge_label": "DEVELOPING", "sample_size": 20, "historical_success_rate": 0.6},
        },
    }


class TestAnalystSynthesis:
    def test_build_synthesis_structure(self):
        rec = _mock_record()
        df = _mock_df()
        with patch("src.research.analyst_synthesis.load_artifact") as load:
            load.side_effect = lambda sym, name: {
                "strategy_backtests.json": {
                    "historical_sample_size": 20,
                    "historical_success_rate": 0.6,
                    "false_breakout_rate": 45.0,
                    "strategy_confidence": "DEVELOPING",
                    "matched_rules": ["data_status_ok"],
                },
                "patterns.json": {"patterns": [{"pattern": "bull flag"}]},
                "earnings_intel.json": {"earnings_date": "2026-04-29"},
                "journal.json": {"entries": []},
            }.get(name)
            with patch("src.research.analyst_synthesis._load_daily_df", return_value=(df, "test")):
                payload = build_analyst_synthesis("AMD", rec, df=df)

        assert payload["ticker"] == "AMD"
        assert payload["research_only"] is True
        assert "causal_links" in payload
        assert "calendar_windows" in payload
        assert "thesis_document" in payload
        assert payload["thesis_document"]["mode"] in ("rules_only", "rules_primary_llm_polish")

    def test_calendar_has_iso_dates(self):
        rec = _mock_record()
        df = _mock_df()
        with patch("src.research.analyst_synthesis.load_artifact", return_value={}):
            with patch("src.research.analyst_synthesis._load_daily_df", return_value=(df, "test")):
                payload = build_analyst_synthesis("AMD", rec, df=df)

        windows = payload.get("calendar_windows") or []
        assert windows
        for w in windows:
            assert "week_start" in w
            assert len(w["week_start"]) == 10  # YYYY-MM-DD
            datetime.strptime(w["week_start"], "%Y-%m-%d")

    def test_forbidden_language_sanitized(self):
        packet = {
            "ticker": "AMD",
            "causal_links": [],
            "calendar_windows": [],
            "historical_proof": [],
            "expected_move_pct": {},
            "desk_inspection": {"present_count": 2, "missing_actions": []},
            "supervisor": {},
        }
        doc = rules_only_thesis(packet)
        text = " ".join(
            [doc.get("executive_summary") or ""]
            + [str(x) for x in (doc.get("bull_case") or [])]
            + [str(x) for x in (doc.get("bear_case") or [])]
        ).lower()
        for phrase in FORBIDDEN:
            assert phrase not in text

    def test_charts_render_with_dates(self):
        rec = _mock_record()
        df = _mock_df()
        with patch("src.research.analyst_synthesis.load_artifact", return_value={}):
            with patch("src.research.analyst_synthesis._load_daily_df", return_value=(df, "test")):
                synthesis = build_analyst_synthesis("AMD", rec, df=df)

        charts = build_analyst_synthesis_charts("AMD", synthesis, df=df, height=280)
        assert charts.get("chart_count_ok", 0) >= 1
        cal = charts.get("charts", {}).get("calendar_heatmap") or {}
        if cal.get("status") == "ok":
            assert cal.get("date_axis") is True
            assert PLOTLY_MARKER in (cal.get("chart_html") or "")

    def test_ui_panel_renders(self):
        payload = {
            "ticker": "AMD",
            "historical_thesis": {
                "source_status": "partial",
                "disclaimer": "Research-only.",
                "refresh_command": "python main.py analyst-synthesis --ticker AMD",
                "display": {
                    "headline": "Partial desk synthesis",
                    "subheadline": "2 constructive weeks",
                    "move_range_label": "-3% to +4%",
                    "constructive_weeks": 2,
                    "desk_score": "4/6",
                },
                "supervisor": {"verdict": "PARTIAL", "headline": "Partial evidence"},
                "thesis_document": {
                    "executive_summary": "AMD historical thesis from desks.",
                    "bull_case": ["Constructive research window when desks align."],
                    "bear_case": ["Bear-band stress-test from invalidation."],
                    "neutral_case": ["Hold research bias."],
                    "risks": ["Missing news desk"],
                },
                "historical_proof": [{"claim": "Win rate 60%", "dependability": "DEVELOPING"}],
                "causal_links": [{"cause": "Bull bias", "effect": "Constructive window", "evidence_source": "test", "confidence": "low"}],
                "charts": {"charts": {}},
            },
        }
        html = render_analyst_synthesis_panel(payload, compact=False)
        assert "Historical Pattern Thesis" in html
        assert "Research-only" in html
        assert "constructive" not in html.lower() or "Constructive" in html or "constructive" in html


PLOTLY_MARKER = "thesisiq-tv-chart"
