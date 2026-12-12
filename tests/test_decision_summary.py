"""Decision summary cards — authoritative score per tier."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.decision_summary import build_decision_summary, format_decision_summary_console
from src.opportunity.scoring import rank_opportunities


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "A",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_score": 72.0,
        "trade_ready_score": 80.0,
        "watchlist_score": 65.0,
        "options_opportunity_score": 40.0,
        "data_freshness": "realtime",
        "price_basis": "yahoo_fast_info_blended",
        "quote_vs_close_pct": 0.5,
        "historical_dependability_label": "DEPENDABLE",
        "discount_label": "Near Discount",
        "data_sources": {"fundamentals": "missing", "earnings": "missing"},
    }
    rec.update(overrides)
    return rec


class TestDecisionSummary:
    def test_trade_ready_headline(self):
        rec = _base_record(opportunity_tier="Trade-Ready Opportunities")
        card = build_decision_summary(rec)
        assert "high-quality candidate" in card["headline"].lower()
        assert card["authoritative_score_label"] == "trade_ready_score"
        assert card["authoritative_score"] == 80.0

    def test_watchlist_uses_watchlist_score(self):
        rec = _base_record(
            opportunity_tier="Watchlist Candidates",
            trade_allowed=False,
            watchlist_note="Wait for reclaim",
        )
        card = build_decision_summary(rec)
        assert card["authoritative_score_label"] == "watchlist_score"
        assert card["authoritative_score"] == 65.0
        assert "watchlist" in card["headline"].lower()

    def test_rank_adds_decision_summary(self):
        rec = _base_record()
        rec["opportunity_tier"] = "Trade-Ready Opportunities"
        ranked = rank_opportunities([rec])
        assert "decision_summary" in ranked[0]
        assert ranked[0]["decision_summary"]["headline"]

    def test_console_format_non_empty(self):
        rec = _base_record(opportunity_tier="Trade-Ready Opportunities")
        rec["decision_summary"] = build_decision_summary(rec)
        text = format_decision_summary_console(rec)
        assert "AMD" in text
        assert "trade_ready_score" in text
