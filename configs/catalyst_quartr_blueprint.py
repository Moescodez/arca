"""
Phase O1 — Official Catalyst / Quartr Analyst grading blueprint (weights sum to 100).

Research-only rubric; manual Quartr CSV only (no Quartr API).
"""

from __future__ import annotations

from typing import Dict, Tuple

CATALYST_QUARTR_CATEGORY_WEIGHTS: Tuple[Dict[str, object], ...] = (
    {"key": "earnings_date_context", "name": "Earnings Date Context", "weight": 7},
    {"key": "earnings_reaction", "name": "Earnings Reaction", "weight": 9},
    {"key": "guidance_quality", "name": "Guidance Quality", "weight": 8},
    {"key": "management_tone", "name": "Management Tone", "weight": 8},
    {"key": "analyst_question_risk", "name": "Analyst Question Risk", "weight": 6},
    {"key": "quartr_notes", "name": "Bullish / Bearish Quartr Notes", "weight": 8},
    {"key": "news_catalyst", "name": "News Catalyst", "weight": 7},
    {"key": "sector_alignment", "name": "Sector Alignment", "weight": 8},
    {"key": "market_alignment", "name": "Market Alignment", "weight": 7},
    {"key": "volume_confirmation", "name": "Volume Confirmation", "weight": 8},
    {"key": "move_attribution", "name": "Move Attribution", "weight": 9},
    {"key": "catalyst_recency", "name": "Catalyst Recency", "weight": 7},
    {"key": "data_completeness", "name": "Data Completeness", "weight": 8},
)

BLUEPRINT_WEIGHT_TOTAL = sum(int(c["weight"]) for c in CATALYST_QUARTR_CATEGORY_WEIGHTS)
assert BLUEPRINT_WEIGHT_TOTAL == 100, (
    f"Catalyst/Quartr weights must sum to 100, got {BLUEPRINT_WEIGHT_TOTAL}"
)

CATALYST_QUARTR_CATEGORY_KEYS: Tuple[str, ...] = tuple(
    str(c["key"]) for c in CATALYST_QUARTR_CATEGORY_WEIGHTS
)

CATALYST_COMPOSITE_BANDS: Tuple[Tuple[float, str, str], ...] = (
    (85.0, "Strong Catalyst Context", "A"),
    (70.0, "Supportive Catalyst Context", "B"),
    (55.0, "Mixed / Unconfirmed Catalyst", "C"),
    (40.0, "Weak Catalyst Context", "D"),
    (0.0, "Insufficient Catalyst Data", "F"),
)

MOVE_DRIVER_LABELS = (
    "Earnings-driven",
    "Guidance-driven",
    "Sector-driven",
    "Momentum/volume-driven",
    "News-driven",
    "Technical-only",
    "Mixed",
    "Unknown",
)

CONFIDENCE_THRESHOLDS = {
    "high": 0.72,
    "medium": 0.45,
}

SPECIAL_CATALYST_LABELS = {
    "etf": ("ETF Catalyst N/A", "N/A"),
    "missing": ("Insufficient Catalyst Data", "N/A"),
}
