"""
Phase I — Catalyst intelligence labels and scoring adjustments.
"""

from __future__ import annotations

EARNINGS_REACTION_LABELS = (
    "Strong Positive Reaction",
    "Weak Positive Reaction",
    "Negative Reaction",
    "Faded Earnings Move",
    "No Clear Reaction",
    "Missing Data",
)

CATALYST_TYPES = (
    "earnings",
    "guidance",
    "analyst upgrade/downgrade",
    "sector momentum",
    "macro move",
    "unusual volume",
    "news hype",
    "technical breakout",
    "unknown",
)

MOVE_QUALITY_LABELS = (
    "Fundamental Move",
    "Momentum Move",
    "Hype / News Move",
    "Sector-Driven Move",
    "Technical Breakout Only",
    "Weak / Unconfirmed Move",
    "Unknown",
)

# Days since last earnings to treat move as earnings-linked.
EARNINGS_RECENCY_DAYS = 12

VOLUME_SPIKE_RATIO = 1.35

CATALYST_WATCHLIST_BONUS = {
    "Fundamental Move": 6.0,
    "Sector-Driven Move": 4.0,
    "Momentum Move": 3.0,
    "Hype / News Move": 0.0,
    "Technical Breakout Only": 2.0,
    "Weak / Unconfirmed Move": -4.0,
    "Unknown": 0.0,
}

CATALYST_OPPORTUNITY_ADJUST = {
    "Fundamental Move": 4.0,
    "Sector-Driven Move": 2.0,
    "Momentum Move": 2.0,
    "Hype / News Move": -2.0,
    "Technical Breakout Only": 1.0,
    "Weak / Unconfirmed Move": -5.0,
    "Unknown": 0.0,
}
