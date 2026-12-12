"""
Market phase classifier for the rules-based grader.

Phases from strategy/rules.md:
accumulation, public_participation, distribution, panic_continuation,
discouragement, unknown
"""

from __future__ import annotations

from typing import Literal, Optional

from src.processors.indicators import IndicatorSnapshot
from src.processors.htf_structure import HTFStructure

MarketPhase = Literal[
    "accumulation",
    "public_participation",
    "distribution",
    "panic_continuation",
    "discouragement",
    "unknown",
]

PrimaryTrend = Literal["bullish", "bearish", "sideways"]


def normalize_primary_trend(indicators: IndicatorSnapshot) -> PrimaryTrend:
    """Map indicator trend labels to strategy primary trend."""
    trend = indicators.trend or "neutral"
    if trend in ("strong_bullish", "bullish"):
        return "bullish"
    if trend in ("strong_bearish", "bearish"):
        return "bearish"
    return "sideways"


def classify_market_phase(
    indicators: IndicatorSnapshot,
    primary_trend: PrimaryTrend,
    htf: Optional[HTFStructure] = None,
) -> MarketPhase:
    """
    Infer market phase from price action, volume, and momentum.

    Uses available snapshot fields only; returns ``unknown`` when data is insufficient.
    """
    if indicators.price <= 0:
        return "unknown"

    vol = indicators.volume_regime
    rsi = indicators.rsi
    premium = htf.premium_discount if htf else None

    if primary_trend == "sideways":
        if vol in ("low", "normal") and 40 <= rsi <= 60:
            return "accumulation"
        return "discouragement" if rsi < 45 else "unknown"

    if primary_trend == "bullish":
        if vol == "high" and rsi >= 55 and indicators.obv_trend == "rising":
            return "public_participation"
        if premium == "premium" and vol == "high" and rsi >= 65:
            return "distribution"
        if vol in ("low", "normal") and rsi < 55:
            return "accumulation"
        return "public_participation" if rsi >= 50 else "accumulation"

    # bearish
    if vol == "high" and rsi <= 35:
        return "panic_continuation"
    if premium == "discount" and vol == "high":
        return "distribution"
    if vol in ("low", "normal") and rsi > 40:
        return "discouragement"
    return "panic_continuation" if rsi <= 40 else "discouragement"


def phase_aligns_with_trend(primary_trend: PrimaryTrend, phase: MarketPhase) -> bool:
    """Return True when phase supports trading with the primary trend."""
    bullish_phases = {"accumulation", "public_participation"}
    bearish_phases = {"distribution", "panic_continuation", "discouragement"}
    sideways_phases = {"accumulation", "discouragement", "unknown"}

    if primary_trend == "bullish":
        return phase in bullish_phases
    if primary_trend == "bearish":
        return phase in bearish_phases
    return phase in sideways_phases
