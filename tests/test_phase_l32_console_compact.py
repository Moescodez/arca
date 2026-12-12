"""Phase L3.2 — Compact console output."""

from __future__ import annotations

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.analyst_reports import enrich_analyst_reports
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.scoring import rank_opportunities

_TRADE_COMMAND_RE = re.compile(
    r"\b(buy now|sell now|take trade|take the trade|you should trade)\b",
    re.I,
)


def _ranked_record(**overrides):
    rec = {
        "ticker": "PLTR",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Watchlist Candidates",
        "opportunity_rank": 1,
        "opportunity_score": 62.0,
        "company_evaluation_label": "Strong Foundation",
        "historical_dependability_label": "DEVELOPING",
        "options_label": "Needs Chain Check",
        "likely_move_driver": "Sector-driven",
        "catalyst_type": "sector momentum",
        "categories": ["Watchlist Candidates", "Custom Watchlist"],
    }
    rec.update(overrides)
    return rank_opportunities([rec])[0]


class TestPhaseL32ConsoleCompact:
    def test_compact_mode_no_full_board_per_category(self):
        ranked = _ranked_record()
        payload = build_grouped_opportunities([ranked])
        compact = format_grouped_console(payload, ranked=[ranked], verbose=False)
        verbose = format_grouped_console(payload, ranked=[ranked], verbose=True)

        assert "RANKED RESEARCH BOARD SUMMARY" in compact
        assert "CATEGORY INDEX" in compact
        assert "PLTR Research Board:" not in compact
        assert compact.count("PLTR") >= 1
        assert "PLTR Research Board:" in verbose

    def test_compact_includes_research_classification(self):
        ranked = _ranked_record()
        payload = build_grouped_opportunities([ranked])
        text = format_grouped_console(payload, ranked=[ranked], verbose=False)
        board = ranked["analyst_reports"]["research_board"]
        assert board["research_classification"] in text

    def test_compact_no_trade_command_language(self):
        ranked = _ranked_record()
        text = format_grouped_console(
            build_grouped_opportunities([ranked]),
            ranked=[ranked],
            verbose=False,
        )
        assert not _TRADE_COMMAND_RE.search(text)
        assert "trade-ready" not in text.lower()

    def test_verbose_flag_available_in_main(self):
        import inspect
        from src.app import opportunity_scan

        assert "verbose_console" in inspect.signature(opportunity_scan.scan_opportunity_universe).parameters

    def test_json_still_has_analyst_reports(self):
        ranked = _ranked_record()
        assert "analyst_reports" in ranked
        assert "research_board_summary" in ranked
        assert ranked["analyst_reports"]["research_board"]

    def test_category_index_is_one_line_per_ticker(self):
        ranked = _ranked_record()
        payload = build_grouped_opportunities([ranked])
        text = format_grouped_console(payload, ranked=[ranked], verbose=False)
        cat_section = text.split("CATEGORY INDEX", 1)[1]
        assert "Board:" not in cat_section or cat_section.count("Board:") <= 1
