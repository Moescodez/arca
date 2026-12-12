"""
Phase M1 — Official Fundamentals Analyst grading blueprint (weights sum to 100).

Research-only rubric; no new data APIs.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

# Each category: key, display name, weight (must total 100)
FUNDAMENTALS_CATEGORY_WEIGHTS: Tuple[Dict[str, object], ...] = (
    {"key": "business_quality", "name": "Business Quality", "weight": 10},
    {"key": "revenue_growth", "name": "Revenue Growth", "weight": 8},
    {"key": "earnings_growth", "name": "Earnings Growth", "weight": 8},
    {"key": "profitability_margins", "name": "Profitability / Margins", "weight": 8},
    {"key": "free_cash_flow", "name": "Free Cash Flow", "weight": 8},
    {"key": "balance_sheet_debt", "name": "Balance Sheet / Debt", "weight": 8},
    {"key": "valuation_risk", "name": "Valuation Risk", "weight": 7},
    {"key": "sector_strength", "name": "Sector Strength", "weight": 7},
    {"key": "moat_competitive", "name": "Moat / Competitive Position", "weight": 7},
    {"key": "management_execution", "name": "Management / Execution", "weight": 6},
    {"key": "earnings_quality", "name": "Earnings Quality", "weight": 8},
    {"key": "catalyst_support", "name": "Catalyst Support", "weight": 8},
    {"key": "risk_flags", "name": "Risk Flags", "weight": 7},
)

BLUEPRINT_WEIGHT_TOTAL = sum(int(c["weight"]) for c in FUNDAMENTALS_CATEGORY_WEIGHTS)
assert BLUEPRINT_WEIGHT_TOTAL == 100, f"Fundamentals weights must sum to 100, got {BLUEPRINT_WEIGHT_TOTAL}"

FUNDAMENTALS_CATEGORY_KEYS: Tuple[str, ...] = tuple(
    str(c["key"]) for c in FUNDAMENTALS_CATEGORY_WEIGHTS
)

# (min_score_inclusive, foundation_label, letter_grade)
FOUNDATION_LABEL_BANDS: Tuple[Tuple[float, str, str], ...] = (
    (90.0, "Elite Foundation", "A+"),
    (80.0, "Strong Foundation", "A"),
    (70.0, "Good Speculative", "B"),
    (60.0, "Neutral / Needs Proof", "C"),
    (50.0, "Weak Foundation", "D"),
    (0.0, "Avoid / Broken Story", "F"),
)

SPECIAL_FOUNDATION_LABELS = {
    "etf": ("ETF / Foundation N/A", "N/A"),
    "missing": ("Missing Data", "N/A"),
}

# Map new foundation labels to legacy watchlist/opportunity keys where names differ
LEGACY_COMPANY_LABEL_ALIAS = {
    "Elite Foundation": "Strong Foundation",
    "Neutral / Needs Proof": "Neutral",
}

CONFIDENCE_THRESHOLDS = {
    "high": 0.75,
    "medium": 0.45,
}
