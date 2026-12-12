"""Phase V1 — Research-ready finalization tests."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.v1_readiness import assess_v1_readiness
from src.app.v1_validation_report import build_v1_report_payload, write_v1_research_ready_report
from src.opportunity.console_compact import format_grouped_console_compact
from src.opportunity.grouping import build_grouped_opportunities
from src.opportunity.research_board_export import RESEARCH_BOARD_EXPORT_COLUMNS, research_board_row
from src.opportunity.scoring import rank_opportunities

_TRADE_CMD = re.compile(
    r"\b(buy now|sell now|take trade|take the trade|you should trade|trade now)\b",
    re.I,
)


def _rec(**overrides):
    base = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Watchlist Candidates",
        "opportunity_rank": 1,
        "opportunity_score": 62.0,
        "sector": "Technology",
        "theme": ["AI & Semiconductors"],
        "universe": "custom",
        "company_evaluation_label": "Strong Foundation",
        "historical_dependability_label": "DEVELOPING",
        "catalyst_type": "sector momentum",
        "likely_move_driver": "Sector-driven",
        "options_label": "Needs Chain Check",
    }
    base.update(overrides)
    return base


class TestV1Readiness:
    def test_v1_readiness_score_when_files_present(self):
        snap = assess_v1_readiness(run_tests=False)
        assert snap["readiness_score"] >= 85
        assert "Fundamentals blueprint" not in (snap.get("missing_required") or [])

    def test_v1_report_writes(self, tmp_path, monkeypatch):
        import src.app.v1_validation_report as mod

        monkeypatch.setattr(mod, "ROOT", tmp_path)
        paths = write_v1_research_ready_report(run_tests=False)
        assert Path(paths["markdown_path"]).exists()
        assert Path(paths["json_path"]).exists()


class TestV1Console:
    def test_default_compact_no_trade_commands(self):
        ranked = rank_opportunities([_rec()])
        payload = build_grouped_opportunities(ranked)
        text = format_grouped_console_compact(payload, ranked)
        assert "RANKED RESEARCH BOARD SUMMARY" in text
        assert "CATEGORY INDEX" in text
        assert not _TRADE_CMD.search(text)
        assert "trade-ready" not in text.lower()

    def test_compact_has_catalyst_and_fundamentals(self):
        ranked = rank_opportunities([_rec()])
        payload = build_grouped_opportunities(ranked)
        text = format_grouped_console_compact(payload, ranked)
        assert "Catalyst:" in text
        assert "Fundamentals:" in text


class TestV1ExportColumns:
    def test_csv_row_has_v1_fields(self):
        ranked = rank_opportunities([_rec()])
        row = research_board_row(ranked[0], "Custom Watchlist", generated_at="2026-01-01T00:00:00Z")
        for col in (
            "universe",
            "sector",
            "theme",
            "fundamentals_score",
            "technical_grade",
            "catalyst_score",
            "generated_at",
        ):
            assert col in row
        assert "ticker" in RESEARCH_BOARD_EXPORT_COLUMNS
