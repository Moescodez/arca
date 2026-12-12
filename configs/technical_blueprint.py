"""
Phase N1 — Official Technical Analyst grading blueprint (weights sum to 100).

Maps existing rules_grader / indicators / risk_plan / discount / backtest outputs only.
"""

from __future__ import annotations

from typing import Dict, Tuple

TECHNICAL_CATEGORY_WEIGHTS: Tuple[Dict[str, object], ...] = (
    {"key": "trend_structure", "name": "Trend Structure", "weight": 8},
    {"key": "market_phase", "name": "Market Phase", "weight": 7},
    {"key": "price_action", "name": "Price Action", "weight": 8},
    {"key": "pattern_quality", "name": "Pattern Quality", "weight": 8},
    {"key": "volume_confirmation", "name": "Volume Confirmation", "weight": 8},
    {"key": "support_resistance", "name": "Support / Resistance Quality", "weight": 8},
    {"key": "risk_invalidation", "name": "Risk / Invalidation Quality", "weight": 8},
    {"key": "rr_quality", "name": "R/R Quality", "weight": 8},
    {"key": "timeframe_alignment", "name": "Timeframe Alignment", "weight": 7},
    {"key": "backtest_dependability", "name": "Backtest Dependability", "weight": 8},
    {"key": "false_breakout_risk", "name": "False Breakout Risk", "weight": 7},
    {"key": "discount_extension", "name": "Discount / Extension Context", "weight": 7},
    {"key": "data_quality", "name": "Data Quality", "weight": 8},
)

BLUEPRINT_WEIGHT_TOTAL = sum(int(c["weight"]) for c in TECHNICAL_CATEGORY_WEIGHTS)
assert BLUEPRINT_WEIGHT_TOTAL == 100, f"Technical weights must sum to 100, got {BLUEPRINT_WEIGHT_TOTAL}"

TECHNICAL_CATEGORY_KEYS: Tuple[str, ...] = tuple(
    str(c["key"]) for c in TECHNICAL_CATEGORY_WEIGHTS
)

# Rules grader grades (unchanged on record as setup_label)
RULES_GRADE_LABELS = ("A", "B", "C", "No Trade")

# Research display mapping for rules grades
SETUP_GRADE_RESEARCH_LABELS = {
    "A": "A",
    "B": "B",
    "C": "C",
    "No Trade": "Weak Evidence",
}

# Blueprint composite bands (research context only — does not override rules grader)
TECHNICAL_COMPOSITE_BANDS: Tuple[Tuple[float, str], ...] = (
    (85.0, "A"),
    (70.0, "B"),
    (55.0, "C"),
    (0.0, "Weak Evidence"),
)

BACKTEST_EDGE_SCORES = {
    "DEPENDABLE": 90.0,
    "DEVELOPING": 72.0,
    "PROMISING": 65.0,
    "WEAK": 40.0,
    "AVOID": 22.0,
    "INSUFFICIENT": None,
}

CONFIDENCE_THRESHOLDS = {
    "high": 0.75,
    "medium": 0.45,
}
