"""Output and scoring sanity cleanup (pre–Phase L)."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.options_scoring import (
    compute_trade_ready_score,
    enrich_opportunity_scores,
    format_options_console_line,
)
from src.opportunity.score_calibration import enrich_score_calibration, refresh_outdated_warnings
from src.opportunity.scoring import rank_opportunities
from src.opportunity.tiers import TIER_AVOID, TIER_TRADE_READY, build_opportunity_tiers
from src.utils.log_sanitize import mask_secrets


class TestLogSanitize:
    def test_masks_token_in_url(self):
        raw = (
            "HTTPSConnectionPool: GET "
            "https://finnhub.io/api/v1/company-news?symbol=AMD&token=secretkey1234567890abcdef"
        )
        masked = mask_secrets(raw)
        assert "secretkey1234567890abcdef" not in masked
        assert "***REDACTED***" in masked

    def test_masks_apikey_query_param(self):
        raw = "https://api.polygon.io/v2/aggs?apiKey=my_polygon_secret_key_abc"
        masked = mask_secrets(raw)
        assert "my_polygon_secret_key_abc" not in masked
        assert "***REDACTED***" in masked


class TestScoreSanity:
    def test_bad_risk_trade_ready_score_zero(self):
        rec = {
            "ticker": "PLTR",
            "data_status": "OK",
            "risk_status": "BAD_RISK",
            "trade_allowed": False,
            "setup_label": "B",
            "risk_plan": {"risk_reward_ratio": 0.15, "rr_quality": "BAD"},
        }
        assert compute_trade_ready_score(rec) == 0.0
        enriched = enrich_opportunity_scores(rec)
        assert enriched["trade_ready_score"] == 0.0

    def test_watchlist_separate_from_trade_ready(self):
        rec = {
            "ticker": "PLTR",
            "data_status": "OK",
            "risk_status": "BAD_RISK",
            "trade_allowed": False,
            "setup_label": "B",
            "trade_bias": "long",
            "historical_dependability_label": "DEVELOPING",
            "risk_plan": {"risk_reward_ratio": 0.15, "rr_quality": "BAD"},
            "technical_features": {"atr": 2.0, "volume_regime": "normal"},
        }
        ranked = rank_opportunities([rec])[0]
        assert ranked["trade_ready_score"] == 0.0
        assert ranked["watchlist_score"] != ranked["trade_ready_score"]

    def test_pltr_style_avoid_or_low_display_not_inflated_82(self):
        rec = {
            "ticker": "PLTR",
            "data_status": "OK",
            "risk_status": "BAD_RISK",
            "trade_allowed": False,
            "setup_label": "B",
            "trade_bias": "long",
            "historical_dependability_label": "DEVELOPING",
            "risk_plan": {"risk_reward_ratio": 0.15, "rr_quality": "BAD"},
            "technical_features": {"atr": 2.5, "volume_regime": "high"},
            "company_evaluation_label": "Good Speculative",
            "catalyst_type": "unusual volume",
        }
        ranked = rank_opportunities([rec])[0]
        assert ranked["trade_ready_score"] == 0.0
        assert ranked["opportunity_tier"] in (TIER_AVOID, "Watchlist Candidates", "Blocked But Interesting")
        if ranked["opportunity_tier"] == TIER_AVOID:
            assert ranked["opportunity_score"] <= 55.0


class TestOutputCleanup:
    def test_options_line_includes_ticker(self):
        line = format_options_console_line(
            {
                "ticker": "NVDA",
                "options_label": "Too Risky",
                "options_opportunity_score": 22,
                "likely_option_style": "avoid",
                "options_warnings": ["R/R below minimum"],
            }
        )
        assert "NVDA" in line
        assert "Too Risky" in line
        assert "Score 22" in line

    def test_outdated_fundamentals_warning_replaced(self):
        rec = {
            "risk_warning": "Fundamentals and earnings not integrated — research only",
            "data_warnings": ["Fundamentals and earnings not integrated — research only"],
            "company_evaluation_label": "Good Speculative",
            "catalyst_type": "earnings",
        }
        updates = refresh_outdated_warnings(rec)
        assert "partial" in updates["risk_warning"].lower()
        assert "partial" in updates["data_warnings"][0].lower()

    def test_trade_ready_bucket_requires_trade_allowed(self):
        rec = {
            "ticker": "X",
            "setup_label": "A",
            "trade_bias": "long",
            "data_status": "OK",
            "risk_status": "OK",
            "trade_allowed": False,
            "opportunity_tier": TIER_TRADE_READY,
            "trade_ready_score": 0,
            "watchlist_score": 50,
            "options_opportunity_score": 30,
            "opportunity_score": 50,
            "opportunity_rank": 1,
        }
        tiers = build_opportunity_tiers([rec])
        assert tiers["trade_ready_opportunities"] == []


class TestDuplicateSummary:
    def test_opportunity_scan_skips_legacy_final_summary(self):
        import inspect
        from src.app import opportunity_scan

        src = inspect.getsource(opportunity_scan.OpportunityScanner.run)
        assert "emit_legacy_summary=False" in src
        assert "verbose_console=self.verbose_console" in src
        assert "format_scan_summary_console(scan_summary)" not in src

    def test_opportunity_scan_skips_duplicate_decision_cards(self):
        import inspect
        from src.app import opportunity_scan

        src = inspect.getsource(opportunity_scan.OpportunityScanner.run)
        assert "format_decision_summary_console" not in src


class TestPhaseL31OutputCleanup:
    def test_catalyst_line_includes_ticker(self):
        from src.strategy.catalyst_intelligence import format_catalyst_console_line

        line = format_catalyst_console_line(
            {
                "ticker": "PLTR",
                "catalyst_type": "earnings",
                "move_quality": "Unknown",
                "catalyst_score": 40.0,
                "catalyst_summary": "Earnings window context.",
            }
        )
        assert line.startswith("      PLTR |")

    def test_display_blocked_reason_research_wording(self):
        from configs.research_labels import display_blocked_reason

        assert "trade-ready" not in display_blocked_reason("Trade-ready — all gates passed").lower()
        assert "Research gates passed" in display_blocked_reason("Trade-ready — all gates passed")

    def test_grouped_console_dedupes_desk_lines_when_research_board(self):
        from src.opportunity.grouping import format_grouped_console

        row = {
            "ticker": "NVDA",
            "opportunity_rank": 1,
            "setup_label": "B",
            "trade_bias": "long",
            "trade_allowed": True,
            "data_status": "OK",
            "risk_status": "OK",
            "opportunity_tier": "Watchlist Candidates",
            "opportunity_score": 60.0,
            "trade_ready_score": 0.0,
            "watchlist_score": 60.0,
            "options_opportunity_score": 50.0,
            "options_label": "Needs Chain Check",
            "company_evaluation_label": "Good Speculative",
            "catalyst_type": "sector",
            "analyst_reports": {
                "research_board": {
                    "research_classification": "Strong Watchlist Candidate",
                    "analyst_consensus": "Mixed",
                    "key_strengths": ["strong foundation"],
                    "key_risks": ["Quartr notes missing"],
                    "confirmation_needed": "volume",
                    "questions_to_answer_before_deciding": ["Q1?"],
                    "final_research_summary": "NVDA needs more confirmation.",
                    "best_expression_research_view": "Stock/ETF primary",
                }
            },
        }
        payload = {
            "grouped_opportunities": {"Watchlist Candidates": [row]},
            "trade_ready_opportunities": [],
            "watchlist_candidates": [row],
            "blocked_interesting": [],
            "options_ideas_to_monitor": [],
            "avoid_weak_setups": [],
        }
        ranked_row = {**row, "analyst_reports": row["analyst_reports"]}
        compact = format_grouped_console(payload, ranked=[ranked_row], verbose=False)
        verbose = format_grouped_console(payload, ranked=[ranked_row], verbose=True)
        assert "NVDA Research Board:" not in compact
        assert "NVDA | Catalyst:" not in compact
        assert "NVDA Research Board:" in verbose
