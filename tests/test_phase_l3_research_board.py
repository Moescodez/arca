"""Phase L3 — Research Board narrative from analyst_reports."""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.analyst_reports import build_analyst_reports, enrich_analyst_reports
from src.opportunity.research_board import (
    build_research_board_narrative,
    format_research_board_console,
)

_TRADE_COMMAND_RE = re.compile(
    r"\b(buy now|sell now|take trade|take the trade|you should trade|go long now|go short now)\b",
    re.I,
)

_BOARD_FIELDS = (
    "research_classification",
    "analyst_consensus",
    "key_strengths",
    "key_risks",
    "confirmation_needed",
    "questions_to_answer_before_deciding",
    "final_research_summary",
    "best_expression_research_view",
)


def _minimal_record(**overrides):
    rec = {
        "ticker": "PLTR",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Trade-Ready Opportunities",
        "primary_trend": "bullish",
        "market_phase": "public_participation",
        "patterns": ["ascending triangle"],
        "company_evaluation_label": "Strong Foundation",
        "company_evaluation_score": 72.0,
        "business_quality_score": 75.0,
        "growth_story_score": 70.0,
        "financial_risk_score": 35.0,
        "market_behavior_score": 74.0,
        "company_warnings": [],
        "historical_dependability_label": "DEVELOPING",
        "backtest_context_available": True,
        "catalyst_type": "sector momentum",
        "move_quality": "Sector-Driven Move",
        "catalyst_score": 55.0,
        "catalyst_summary": "Sector-aligned momentum context.",
        "likely_move_driver": "Sector-driven",
        "earnings_reaction_label": "No Clear Reaction",
        "options_opportunity_score": 60.0,
        "options_label": "Needs Chain Check",
        "likely_option_style": "call",
        "manual_chain_check_required": True,
        "options_warnings": [],
        "risk_plan": {"rr_quality": "OK", "invalidation_quality": "OK"},
        "block_reasons": [],
        "discount_label": "Near Discount",
        "discount_zone_score": 62.0,
        "quartr_summary_available": False,
    }
    rec.update(overrides)
    return rec


def _board_blob(board: dict) -> str:
    return " ".join(
        str(v)
        for v in [
            board.get("research_classification"),
            board.get("analyst_consensus"),
            board.get("confirmation_needed"),
            board.get("final_research_summary"),
            board.get("best_expression_research_view"),
            " ".join(board.get("key_strengths") or []),
            " ".join(board.get("key_risks") or []),
            " ".join(board.get("questions_to_answer_before_deciding") or []),
        ]
        if v
    )


class TestPhaseL3ResearchBoard:
    def test_summary_from_all_seven_desks(self):
        reports = build_analyst_reports(_minimal_record())
        assert set(reports.keys()) == {
            "fundamentals",
            "technical",
            "backtest",
            "catalyst_quartr",
            "options",
            "risk",
            "research_board",
        }
        board = reports["research_board"]
        for field in _BOARD_FIELDS:
            assert field in board, f"missing {field}"

    def test_bad_risk_prevents_high_quality_candidate(self):
        rec = _minimal_record(
            risk_status="BAD_RISK",
            trade_allowed=False,
            opportunity_tier="Trade-Ready Opportunities",
            risk_plan={"rr_quality": "BAD", "invalidation_quality": "OK"},
            block_reasons=["R/R below threshold"],
        )
        reports = build_analyst_reports(rec)
        board = reports["research_board"]
        assert board["research_classification"] != "High-Quality Candidate"
        assert board["research_classification"] == "Risk Problem"

    def test_backtest_avoid_in_risks(self):
        rec = _minimal_record(historical_dependability_label="AVOID")
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        risks_text = " ".join(board["key_risks"]).lower()
        assert "weak historical" in risks_text or "historical" in risks_text

    def test_strong_fundamentals_weak_setup_phrase(self):
        rec = _minimal_record(
            company_evaluation_label="Strong Foundation",
            setup_label="C",
            opportunity_tier="Watchlist Candidates",
        )
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        summary = board["final_research_summary"].lower()
        assert "good company" in summary and "weak setup" in summary

    def test_missing_quartr_handled_honestly(self):
        rec = _minimal_record(quartr_summary_available=False)
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        risks = " ".join(board["key_risks"]).lower()
        summary = board["final_research_summary"].lower()
        assert "quartr" in risks or "quartr" in summary
        assert "missing" in risks or "missing" in summary

    def test_options_too_risky_not_clean_expression(self):
        rec = _minimal_record(options_label="Too Risky")
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        expr = board["best_expression_research_view"].lower()
        assert "options" in expr
        assert "not clean" in expr or "stock/etf" in expr

    def test_no_trade_command_language(self):
        rec = _minimal_record()
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        blob = _board_blob(board)
        assert not _TRADE_COMMAND_RE.search(blob)
        assert "trade-ready" not in blob.lower()
        assert "take trade" not in blob.lower()

    def test_enrich_attaches_research_board_summary(self):
        updates = enrich_analyst_reports(_minimal_record())
        assert "research_board_summary" in updates
        assert updates["research_board_summary"] == updates["analyst_reports"]["research_board"]

    def test_console_formatter_concise(self):
        rec = _minimal_record()
        rec.update(enrich_analyst_reports(rec))
        line = format_research_board_console(rec)
        assert "PLTR Research Board:" in line
        assert "Classification:" in line
        assert len(line) < 1200

    def test_technical_strong_fundamentals_missing_phrase(self):
        rec = _minimal_record(
            setup_label="A",
            company_evaluation_label="Missing Data",
            quartr_summary_available=False,
        )
        board = build_research_board_narrative(rec, build_analyst_reports(rec))
        summary = board["final_research_summary"].lower()
        assert "technical" in summary and "incomplete" in summary
