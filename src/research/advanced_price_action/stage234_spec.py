"""Frozen definitions for the bounded autonomous Stage 2–4 run."""

from __future__ import annotations

import hashlib
import json
from typing import Any


FROZEN_AT = "2026-10-25T23:55:00-04:00"


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_stage234_spec() -> dict[str, Any]:
    spec: dict[str, Any] = {
        "schema_version": "advanced_price_action_stage234_spec_v1",
        "frozen_at": FROZEN_AT,
        "research_partition": "development_only_2025-03-17_2026-01-02",
        "products": ["RTY", "M2K"],
        "source": "admitted Massive contract-specific one-minute futures bars",
        "session": {"timezone": "America/New_York", "rth": ["09:30", "16:00"]},
        "execution_timeframe_minutes": 5,
        "context_timeframes_minutes": [15, 60],
        "daily_context": "UNAVAILABLE: no separately admitted contract-specific EMA200 warm-up",
        "pivot": {"left_bars": 2, "right_bars": 2,
                  "availability": "after both right-hand bars close"},
        "volume": {"baseline_sessions": 63,
                   "comparison": "same RTH clock slot in prior eligible sessions only"},
        "stage2": {
            "zone_half_width_atr": 0.10,
            "opening_range_et": ["09:30", "09:45"],
            "levels": [
                "PREVIOUS_SESSION_HIGH", "PREVIOUS_SESSION_LOW",
                "OPENING_RANGE_HIGH", "OPENING_RANGE_LOW",
                "SESSION_VWAP", "EMA20", "EMA50", "EMA200",
            ],
            "event_families": ["REJECTION", "BREAKOUT_RETEST", "FAILED_BREAKOUT_RECLAIM"],
            "breakout_retest_window_bars": 6,
            "failed_breakout_window_bars": 3,
            "outcome_horizon_bars": 12,
            "outcome": "first +1 ATR directional MFE before -1 ATR MAE; signed close return at horizon",
            "encounter_policy": (
                "completed bar overlaps level +/- 0.10 ATR; first versus repeated encounter is counted per session and level"
            ),
            "rejection": (
                "bar enters the zone and closes beyond the same-side boundary with candle direction away from the level"
            ),
            "breakout": "prior close is not beyond the far boundary and completed close crosses the far boundary",
            "retest": "within six completed bars, price revisits the zone and closes on the breakout side",
            "failed_reclaim": "within three completed bars after breakout, close crosses the opposite zone boundary",
        },
        "stage3": {
            "timeframes_minutes": [5, 15],
            "outcome_horizon_bars": {"5": 12, "15": 8},
            "candle_patterns": [
                "BULLISH_HARAMI", "BEARISH_HARAMI", "BULLISH_ENGULFING",
                "BEARISH_ENGULFING", "HAMMER", "SHOOTING_STAR", "DOJI_REVERSAL",
                "MORNING_STAR", "EVENING_STAR",
            ],
            "candle_rules": {
                "doji": "real body <=10% of high-low range",
                "small_body": "real body <=30% of high-low range",
                "strong_body": "real body >=50% of high-low range",
                "hammer": "body <=35% of range, lower shadow >=2x body, upper shadow <=body",
                "shooting_star": "body <=35% of range, upper shadow >=2x body, lower shadow <=body",
                "harami": "current real body strictly inside prior real body; opposite candle colors",
                "engulfing": "current real body covers prior real body; opposite candle colors",
                "stars": "strong first body, small middle body, third opposite close beyond first-body midpoint",
                "prior_trend": "last completed bar's causal trend state must oppose the expected reversal direction",
            },
            "chart_patterns": [
                "BULLISH_FLAG", "BEARISH_FLAG", "BULLISH_PENNANT", "BEARISH_PENNANT",
                "ASCENDING_TRIANGLE", "DESCENDING_TRIANGLE", "SYMMETRICAL_TRIANGLE",
                "DOUBLE_TOP", "DOUBLE_BOTTOM", "HEAD_AND_SHOULDERS", "INVERSE_HEAD_AND_SHOULDERS",
            ],
            "chart_rules": {
                "tolerance_atr": 0.25,
                "minimum_pivot_separation_bars": 4,
                "pole_window_bars": 12,
                "pole_minimum_atr": 2.0,
                "consolidation_bars": 6,
                "maximum_retracement_fraction": 0.50,
                "confirmation": "completed close beyond the frozen causal pattern boundary",
                "deduplication": "one confirmed event per pattern, direction, and RTH session",
            },
            "matched_control": (
                "non-pattern completed bars matched on product, timeframe, prior trend direction, "
                "30-minute RTH clock bin, and volume-state availability"
            ),
        },
        "stage4": {
            "source_entries": "frozen fixed-q2 M2K 1-minute confirmed-breakout 3R native ledger",
            "admissible_entries": "only sessions admitted without missing regular-session minutes",
            "features": [
                "15m established trend", "1h primary trend", "EMA20/50/200 side",
                "session VWAP side", "relative-volume state", "near frozen level",
                "most recent confirmed candlestick", "most recent confirmed chart pattern",
            ],
            "decision_time": "last completed source bar at or before native entry timestamp",
            "policy": (
                "explanatory attribution only unless a preregistered Stage 2/3 result survives sample and Holm gates"
            ),
            "multiple_testing": "Holm correction across non-empty binary feature comparisons",
        },
        "uncertainty": {
            "rate_interval": "Wilson 95%",
            "mean_difference_interval": "RTH-session cluster bootstrap 95%, 2000 draws, seed 2341",
            "minimum_group_events": 30,
            "minimum_group_sessions": 20,
        },
        "order_flow": {
            "status": "BLOCKED_WITH_CURRENT_LOCAL_DATA",
            "reason": (
                "admitted bars contain aggregate OHLCV, not licensed historical trades/quotes/depth; "
                "no authorized historical TradingView footprint export is present"
            ),
            "proxy_policy": "bar patterns may be studied as price/volume proxies but never relabeled as order flow",
        },
        "preserved_validation_candidate_plan_sha256": (
            "6e0ed54cf5bf283ac66ab18d8b35c8c6566180e1c9684dd73192eb6502d4c903"
        ),
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    spec["spec_sha256"] = _digest(spec)
    return spec

