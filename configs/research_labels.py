"""
Phase L1 — Research Analyst Network display labels.

Internal field names and tier keys stay unchanged for tests and JSON stability.
Use these helpers only for console output, docs, and user-facing strings.
"""

from __future__ import annotations

from typing import Optional

# Internal tier keys (do not rename without a migration phase).
TIER_TRADE_READY_INTERNAL = "Trade-Ready Opportunities"
TIER_WATCHLIST_INTERNAL = "Watchlist Candidates"
TIER_BLOCKED_INTERNAL = "Blocked But Interesting"
TIER_OPTIONS_INTERNAL = "Options Ideas To Monitor"
TIER_AVOID_INTERNAL = "Avoid / Weak Setups"

TIER_DISPLAY_LABELS = {
    TIER_TRADE_READY_INTERNAL: "High-Quality Candidates",
    TIER_WATCHLIST_INTERNAL: "Strong Watchlist Candidates",
    TIER_BLOCKED_INTERNAL: "Needs More Confirmation",
    TIER_OPTIONS_INTERNAL: "Options Ideas To Monitor",
    TIER_AVOID_INTERNAL: "Avoid / Poor Evidence",
}

# Legacy scan_summary final_action values (internal).
FINAL_ACTION_TRADE = "TRADE"
FINAL_ACTION_WATCH = "WATCH"
FINAL_ACTION_NO_TRADE = "NO TRADE"

RESEARCH_CLASSIFICATION_DISPLAY = {
    FINAL_ACTION_TRADE: "High-Quality Candidate (gates passed)",
    FINAL_ACTION_WATCH: "Strong Watchlist / Needs Confirmation",
    FINAL_ACTION_NO_TRADE: "Weak Evidence / Risk Problem",
}

SETUP_GRADE_DISPLAY = {
    "No Trade": "Weak Evidence",
    "A": "A",
    "B": "B",
    "C": "C",
}

CONSOLE_SECTION_HEADERS = {
    "FINAL_DECISION_SUMMARY": "RESEARCH BOARD SUMMARY",
    "FINAL_ACTION": "RESEARCH CLASSIFICATION",
    "TOP_SETUPS": "TOP RESEARCH BRIEFS",
    "BLOCKED_BUT_INTERESTING": "NEEDS MORE CONFIRMATION",
    "OPPORTUNITY_TIERS": "RESEARCH BOARD TIERS",
    "TOP_DECISION_CARDS": "TOP RESEARCH BRIEFS (High-Quality Candidates)",
}


def display_tier(internal_tier: Optional[str]) -> str:
    """Map internal opportunity_tier to user-facing research label."""
    if not internal_tier:
        return "Unclassified"
    return TIER_DISPLAY_LABELS.get(internal_tier, internal_tier)


def display_research_classification(final_action: Optional[str]) -> str:
    """Map internal final_action (TRADE/WATCH/NO TRADE) to research classification."""
    if not final_action:
        return "Unclassified"
    return RESEARCH_CLASSIFICATION_DISPLAY.get(final_action, final_action)


def display_risk_gate(trade_allowed: bool) -> str:
    """User-facing risk gate status."""
    return "Risk Gate Passed" if trade_allowed else "Risk Gate Failed"


def display_risk_gate_yes_no(label: Optional[str]) -> str:
    """Map YES/NO trade_allowed_label to research wording."""
    if label == "YES":
        return "Risk Gate Passed"
    if label == "NO":
        return "Risk Gate Failed"
    return label or "Risk Gate Unknown"


def display_setup_grade(setup_label: Optional[str]) -> str:
    """Map rules setup_label for display (No Trade → Weak Evidence)."""
    if not setup_label:
        return "Unknown"
    return SETUP_GRADE_DISPLAY.get(setup_label, setup_label)


def display_blocked_reason(summary: Optional[str]) -> str:
    """Map internal blocked-reason text to research-facing console wording."""
    if not summary:
        return ""
    text = str(summary)
    replacements = (
        ("Trade-ready — all gates passed", "Research gates passed"),
        ("for trade-ready", "for high-quality research"),
        ("before trade-ready", "before high-quality research"),
        ("Trade not allowed", "Risk gate failed"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    return text


def display_tier_headline_prefix(internal_tier: str) -> str:
    """Short prefix for tier headline lines in grouped console."""
    mapping = {
        TIER_TRADE_READY_INTERNAL: "Top High-Quality Candidates",
        TIER_WATCHLIST_INTERNAL: "Top Strong Watchlist Candidates",
        TIER_BLOCKED_INTERNAL: "Needs More Confirmation",
        TIER_OPTIONS_INTERNAL: "Options Ideas To Monitor",
        TIER_AVOID_INTERNAL: "Avoid / Poor Evidence",
    }
    return mapping.get(internal_tier, internal_tier)
