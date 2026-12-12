"""Phase L2 — Analyst report envelope."""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.analyst_reports import build_analyst_reports, enrich_analyst_reports
from src.opportunity.scoring import rank_opportunities

_TRADE_COMMAND_RE = re.compile(
    r"\b(buy now|sell now|take trade|take the trade|you should trade|go long now|go short now)\b",
    re.I,
)


def _minimal_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "primary_trend": "bullish",
        "market_phase": "public_participation",
        "patterns": ["ascending triangle"],
        "company_evaluation_label": "Good Speculative",
        "company_evaluation_score": 68.0,
        "business_quality_score": 70.0,
        "growth_story_score": 65.0,
        "financial_risk_score": 40.0,
        "market_behavior_score": 72.0,
        "company_warnings": [],
        "historical_dependability_label": "DEVELOPING",
        "historical_win_rate": 58.0,
        "historical_sample_size": 24,
        "historical_false_breakout_rate": 30.0,
        "historical_avg_realized_rr": 1.4,
        "backtest_context_available": True,
        "backtest_context_note": "Developing edge on matched pattern.",
        "matched_pattern_stats": [],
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
        "options_warnings": ["Manual option chain review required"],
        "risk_plan": {"rr_quality": "OK", "invalidation_quality": "OK"},
        "block_reasons": [],
        "discount_label": "Near Discount",
        "discount_zone_score": 62.0,
    }
    rec.update(overrides)
    return rec


DESK_KEYS = (
    "fundamentals",
    "technical",
    "backtest",
    "catalyst_quartr",
    "options",
    "risk",
    "research_board",
)


class TestPhaseL2AnalystReports:
    def test_all_seven_desks_present(self):
        reports = build_analyst_reports(_minimal_record())
        assert set(reports.keys()) == set(DESK_KEYS)

    def test_fundamentals_payload_fields(self):
        from src.strategy.fundamentals_analyst import apply_fundamentals_blueprint

        fund_data = {
            "available": True,
            "market_cap": 200e9,
            "profit_margin": 0.25,
            "revenue_growth": 0.15,
            "earnings_growth": 0.12,
            "total_cash": 5e9,
            "total_debt": 2e9,
            "free_cashflow": 4e9,
            "sector": "Technology",
            "trailing_pe": 40.0,
            "beta": 1.5,
            "average_volume": 30_000_000,
        }
        rec = {**_minimal_record(), **apply_fundamentals_blueprint(_minimal_record(), fund_data)}
        desk = build_analyst_reports(rec)["fundamentals"]
        for key in (
            "fundamentals_score",
            "fundamentals_grade",
            "company_label",
            "category_scores",
            "strengths",
            "risks",
            "missing_data",
            "company_strengths",
            "company_risks",
            "fundamentals_confidence",
            "fundamentals_summary",
            "fundamentals_evidence",
            "top_fundamental_strengths",
            "top_fundamental_risks",
            "missing_fundamental_inputs",
            "confidence_explanation",
        ):
            assert key in desk
        assert len(desk["fundamentals_evidence"]) == 13

    def test_technical_payload_n2_fields(self):
        from src.strategy.technical_analyst import apply_technical_blueprint

        rec = {**_minimal_record(), **apply_technical_blueprint(_minimal_record())}
        desk = build_analyst_reports(rec)["technical"]
        assert len(desk.get("technical_evidence") or []) == 13
        assert "top_technical_strengths" in desk
        assert "technical_confidence_explanation" in desk

    def test_research_board_no_trade_commands(self):
        reports = build_analyst_reports(_minimal_record())
        board = reports["research_board"]
        blob = " ".join(
            str(v) for v in [
                board.get("final_research_summary"),
                board.get("confirmation_needed"),
                reports["fundamentals"].get("fundamentals_summary"),
                reports["options"].get("options_summary"),
            ]
            if v
        )
        assert not _TRADE_COMMAND_RE.search(blob)
        assert "trade-ready" not in blob.lower()
        assert "take trade" not in blob.lower()

    def test_missing_data_does_not_crash(self):
        reports = build_analyst_reports({"ticker": "ZZZZ"})
        assert set(reports.keys()) == set(DESK_KEYS)
        assert reports["fundamentals"]["company_label"] == "Missing Data"

    def test_enrich_attaches_to_record(self):
        updates = enrich_analyst_reports(_minimal_record())
        assert "analyst_reports" in updates
        assert "research_board_summary" in updates
        assert "research_board" in updates["analyst_reports"]
        assert updates["research_board_summary"] == updates["analyst_reports"]["research_board"]

    def test_rank_pipeline_keeps_legacy_fields(self):
        ranked = rank_opportunities([_minimal_record()])[0]
        assert "analyst_reports" in ranked
        assert "setup_label" in ranked
        assert "trade_allowed" in ranked
        assert "opportunity_score" in ranked
        assert ranked["analyst_reports"]["research_board"]["research_classification"]

    def test_legacy_fields_still_present_after_envelope(self):
        ranked = rank_opportunities([_minimal_record()])[0]
        for key in (
            "setup_label",
            "trade_allowed",
            "opportunity_score",
            "options_label",
            "company_evaluation_label",
            "catalyst_type",
            "decision_summary",
        ):
            assert key in ranked
