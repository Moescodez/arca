"""Phase L1 — Research Analyst Network display label mapping."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.research_labels import (
    TIER_AVOID_INTERNAL,
    TIER_BLOCKED_INTERNAL,
    TIER_TRADE_READY_INTERNAL,
    TIER_WATCHLIST_INTERNAL,
    display_research_classification,
    display_risk_gate,
    display_risk_gate_yes_no,
    display_setup_grade,
    display_tier,
)


class TestResearchLabels:
    def test_tier_display_mapping(self):
        assert display_tier(TIER_TRADE_READY_INTERNAL) == "High-Quality Candidates"
        assert display_tier(TIER_WATCHLIST_INTERNAL) == "Strong Watchlist Candidates"
        assert display_tier(TIER_BLOCKED_INTERNAL) == "Needs More Confirmation"
        assert display_tier(TIER_AVOID_INTERNAL) == "Avoid / Poor Evidence"

    def test_internal_tier_unchanged_in_mapping_keys(self):
        assert TIER_TRADE_READY_INTERNAL == "Trade-Ready Opportunities"

    def test_risk_gate_display(self):
        assert display_risk_gate(True) == "Risk Gate Passed"
        assert display_risk_gate(False) == "Risk Gate Failed"
        assert display_risk_gate_yes_no("YES") == "Risk Gate Passed"
        assert display_risk_gate_yes_no("NO") == "Risk Gate Failed"

    def test_research_classification_display(self):
        assert "High-Quality" in display_research_classification("TRADE")
        assert "Watchlist" in display_research_classification("WATCH")
        assert "Weak" in display_research_classification("NO TRADE")

    def test_setup_grade_no_trade(self):
        assert display_setup_grade("No Trade") == "Weak Evidence"
        assert display_setup_grade("A") == "A"
