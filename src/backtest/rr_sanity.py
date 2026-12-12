"""
Backtest R/R sanity and outlier cleanup (Phase 14.5).

Validates stop/target geometry and prevents unrealistic R/R from distorting summaries.
Research-only — no execution changes.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import List, Literal, Optional, Tuple

from configs.settings import MIN_RR

MIN_STOP_DISTANCE_PCT = 0.5
MAX_RR_PLANNED = 10.0
RR_CAP_FOR_AVERAGE = 10.0
MAX_TARGET_DISTANCE_PCT = 50.0

Direction = Literal["bullish", "bearish"]


@dataclass
class RRSanityStats:
    total_trades: int = 0
    valid_trades: int = 0
    invalid_trades: int = 0
    rr_outliers: int = 0
    raw_average_rr_planned: float = 0.0
    capped_average_rr_planned: float = 0.0
    median_rr_planned: float = 0.0
    average_rr_realized: float = 0.0


def stop_distance_pct(entry_price: float, stop_price: float) -> float:
    if entry_price <= 0:
        return 0.0
    return round(abs(entry_price - stop_price) / entry_price * 100, 4)


def target_distance_pct(entry_price: float, target_price: float) -> float:
    if entry_price <= 0:
        return 0.0
    return round(abs(target_price - entry_price) / entry_price * 100, 4)


def compute_rr_planned(entry_price: float, stop_price: float, target_price: float) -> float:
    risk = abs(entry_price - stop_price)
    reward = abs(target_price - entry_price)
    if risk <= 0:
        return 0.0
    return round(reward / risk, 4)


def enforce_minimum_stop(
    entry_price: float,
    stop_price: float,
    direction: str,
    *,
    min_pct: float = MIN_STOP_DISTANCE_PCT,
) -> float:
    """Widen stop to at least min_pct away from entry."""
    if entry_price <= 0:
        return stop_price
    min_dist = entry_price * (min_pct / 100.0)
    if direction == "bullish":
        if entry_price - stop_price < min_dist:
            return round(entry_price - min_dist, 4)
    elif direction == "bearish":
        if stop_price - entry_price < min_dist:
            return round(entry_price + min_dist, 4)
    return stop_price


def cap_target_to_max_rr(
    entry_price: float,
    stop_price: float,
    target_price: float,
    direction: str,
    *,
    max_rr: float = MAX_RR_PLANNED,
) -> float:
    """Cap target so planned R/R does not exceed max_rr."""
    risk = abs(entry_price - stop_price)
    if risk <= 0 or entry_price <= 0:
        return target_price
    max_reward = risk * max_rr
    if direction == "bullish":
        if target_price - entry_price > max_reward:
            return round(entry_price + max_reward, 4)
    elif direction == "bearish":
        if entry_price - target_price > max_reward:
            return round(entry_price - max_reward, 4)
    return target_price


def validate_trade_geometry(
    entry_price: float,
    stop_price: float,
    target_price: float,
    direction: str,
) -> Optional[str]:
    if entry_price <= 0 or stop_price <= 0 or target_price <= 0:
        return "non_positive_price"
    if direction == "bullish":
        if not (stop_price < entry_price < target_price):
            return "invalid_bullish_geometry"
    elif direction == "bearish":
        if not (target_price < entry_price < stop_price):
            return "invalid_bearish_geometry"
    else:
        return "unknown_direction"
    return None


def evaluate_rr_sanity(
    *,
    entry_price: float,
    stop_price: float,
    target_price: float,
    direction: str,
    rr_planned: float,
) -> Tuple[float, float, float, bool, bool, str]:
    """
    Return (stop_dist_pct, target_dist_pct, rr_outlier, valid_for_summary, invalid_reason).
    """
    stop_pct = stop_distance_pct(entry_price, stop_price)
    target_pct = target_distance_pct(entry_price, target_price)
    rr_outlier = rr_planned > MAX_RR_PLANNED

    geometry_reason = validate_trade_geometry(entry_price, stop_price, target_price, direction)
    if geometry_reason:
        return stop_pct, target_pct, rr_outlier, False, geometry_reason

    if stop_pct <= 0:
        return stop_pct, target_pct, rr_outlier, False, "zero_stop_distance"

    if stop_pct < MIN_STOP_DISTANCE_PCT:
        return stop_pct, target_pct, rr_outlier, False, f"stop_too_tight_{stop_pct:.2f}pct"

    if target_pct > MAX_TARGET_DISTANCE_PCT:
        return stop_pct, target_pct, rr_outlier, False, f"target_too_far_{target_pct:.2f}pct"

    if rr_outlier:
        return stop_pct, target_pct, True, True, ""

    if rr_planned < 0:
        return stop_pct, target_pct, False, False, "negative_rr_planned"

    return stop_pct, target_pct, False, True, ""


def summarize_rr_stats(trades) -> RRSanityStats:
    """Aggregate R/R sanity metrics from trades with sanity fields attached."""
    stats = RRSanityStats(total_trades=len(trades))
    if not trades:
        return stats

    valid = [t for t in trades if getattr(t, "valid_for_summary", True)]
    invalid = [t for t in trades if not getattr(t, "valid_for_summary", True)]
    outliers = [t for t in valid if getattr(t, "rr_outlier", False)]
    rr_for_avg = [t for t in valid if not getattr(t, "rr_outlier", False)]

    stats.valid_trades = len(valid)
    stats.invalid_trades = len(invalid)
    stats.rr_outliers = len(outliers)

    if valid:
        planned_all = [t.rr_planned for t in valid]
        stats.raw_average_rr_planned = round(sum(planned_all) / len(planned_all), 4)
        stats.median_rr_planned = round(statistics.median(planned_all), 4)
        stats.capped_average_rr_planned = round(
            sum(min(t.rr_planned, RR_CAP_FOR_AVERAGE) for t in valid) / len(valid),
            4,
        )

    if rr_for_avg:
        stats.average_rr_realized = round(
            sum(t.rr_realized for t in rr_for_avg) / len(rr_for_avg),
            4,
        )
    elif valid:
        stats.average_rr_realized = round(
            sum(t.rr_realized for t in valid) / len(valid),
            4,
        )

    return stats


def rr_quality_label(rr_planned: float) -> str:
    if rr_planned >= MIN_RR:
        return "GOOD"
    if rr_planned >= 1.0:
        return "WEAK"
    return "BAD"
