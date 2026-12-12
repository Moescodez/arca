"""Frozen Stage 1 definitions for trend, retracement, volume, and exits."""

from __future__ import annotations

import hashlib
import json
from typing import Any


FROZEN_AT = "2026-10-25T22:25:00-04:00"


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_stage1_spec() -> dict[str, Any]:
    spec: dict[str, Any] = {
        "schema_version": "advanced_price_action_stage1_spec_v1",
        "frozen_at": FROZEN_AT,
        "research_partition": "development_only_2025-03-17_2026-01-02",
        "validation_and_holdout_accessed": False,
        "instruments": ["RTY", "M2K"],
        "source": "Massive contract-specific one-minute futures bars",
        "session": {"timezone": "America/New_York", "rth": ["09:30", "16:00"]},
        "timeframes_minutes": [1, 5, 15, 60, 390],
        "timeframe_policy": (
            "bars are independently resampled within admitted RTH sessions; incomplete "
            "60-minute or daily bars are excluded"
        ),
        "contract_roll_policy": (
            "use original selected-contract prices; reset price-indicator warm-up, pivots, "
            "impulses, and episodes at every causal contract transition; preserve the "
            "instrument-level same-clock volume history with a roll quality flag"
        ),
        "pivot": {
            "left_bars": 2,
            "right_bars": 2,
            "tie_policy": "strictly greater/less on the left and greater/less-or-equal on the right",
            "availability": "pivot bar close plus two subsequently completed bars",
        },
        "indicators": {
            "ema_spans": [20, 50, 200],
            "ema_slope_bars": 5,
            "atr_period": 14,
            "minimum_progress_atr": 1.0,
        },
        "trend_states": {
            "BULLISH": "last two confirmed highs and lows rise; close>EMA20>EMA50; EMA20 slope>0",
            "BEARISH": "last two confirmed highs and lows fall; close<EMA20<EMA50; EMA20 slope<0",
            "TRANSITIONING": "confirmed structure conflicts with EMA20 position/slope or an opposite structural break closes",
            "NEUTRAL": "none of the other deterministic states applies",
            "ESTABLISHED": "directional structure plus aligned EMA20/50/200 slopes and at least 1 ATR progress",
            "PROVISIONAL": "directional structure and EMA20/50 alignment without the established conditions",
        },
        "retracement": {
            "fraction_definition": "distance back from current causal impulse extreme divided by impulse size",
            "observed_price": "completed-bar close; wick depth is retained as event evidence only",
            "minimum_impulse_atr": 1.0,
            "buckets": {
                "SHALLOW": [0.0, 0.20],
                "ORDINARY": [0.20, 0.30],
                "REVERSAL_WARNING": [0.30, 0.50],
                "DEEP_OR_INVALID": [0.50, None],
            },
            "negative_fraction": "directional extension; update the observed impulse extreme causally",
            "maximum_tracking_bars": {"1": 60, "5": 36, "15": 24, "60": 12, "390": 10},
            "outcome_horizon_bars": {"1": 30, "5": 12, "15": 8, "60": 4, "390": 3},
            "continuation_success": "at least +1 ATR MFE before -1 ATR MAE over the fixed horizon",
            "reversal_success": "at least -1 ATR MAE before +1 ATR MFE over the fixed horizon",
        },
        "volume": {
            "baseline_sessions": 63,
            "comparison": "same session-clock slot in prior eligible sessions only",
            "minimum_history": 63,
            "states": {
                "LOW_VOLUME": [None, 0.70],
                "NORMAL_VOLUME": [0.70, 1.30],
                "ELEVATED_VOLUME": [1.30, 2.00],
                "EXCEPTIONAL_VOLUME": [2.00, None],
                "UNKNOWN": "inadequate prior comparable sessions or zero median",
            },
            "opposing": "bear candle in a bullish impulse or bull candle in a bearish impulse",
        },
        "confirmed_reversal": {
            "warning": "first closed bar entering 30-50% retracement with elevated or exceptional opposing volume",
            "confirmation_window_bars": 6,
            "confirmation": "closed bar breaks the latest causally confirmed structural pivot against the impulse",
        },
        "uncertainty": {
            "rate_interval": "Wilson 95%",
            "mean_interval": "session-cluster bootstrap 95%, 2000 draws, seed 1729",
            "trend_duration": "Kaplan-Meier survival with right-censored terminal episodes",
        },
        "trade_management": {
            "source_entries": "frozen fixed-q2 M2K 1-minute confirmed-breakout 3R native ledger",
            "quantity": 2,
            "hard_stop": "opposite 09:30-09:45 ET opening-range boundary",
            "forced_flat_et": "15:55",
            "point_value_usd": 5.0,
            "tick_size_points": 0.10,
            "round_turn_cost_usd_per_contract": 1.22,
            "total_adverse_slippage_ticks_per_side": 1,
            "variants": {
                "FIXED_3R": "unchanged native baseline",
                "PARTIAL_3R_STRUCTURAL_RUNNER": "one contract at 3R; one trails causally confirmed structure",
                "FULL_STRUCTURAL_TRAIL": "two contracts retain hard stop and trail confirmed structure; no target",
                "CONFIRMED_REVERSAL_EXIT": "two contracts exit on causal confirmed-reversal event; hard stop remains active",
            },
            "ambiguous_bar_policy": "protective stop is evaluated before favorable exits",
        },
        "hypotheses": [
            {
                "id": "retracement_30_50_opposing_volume_v1",
                "prediction": "30-50% retracement plus abnormal opposing volume has higher reversal frequency than depth alone",
                "comparator": "30-50% retracement without abnormal opposing volume",
                "null": "no difference in reversal frequency or forward ATR-normalized return",
            },
            {
                "id": "ordinary_pullback_continuation_v1",
                "prediction": "20-30% pullbacks continue more often than 30-50% warnings",
                "comparator": "30-50% retracement events",
                "null": "no difference in continuation frequency",
            },
            {
                "id": "trend_aware_exit_capture_v1",
                "prediction": "causal trend-aware exits improve MFE capture without violating hard risk limits",
                "comparator": "unchanged native fixed-3R exits on identical entries",
                "null": "no improvement in net P&L, MFE capture, drawdown, or account survival",
            },
        ],
        "broker_execution_enabled": False,
    }
    spec["spec_sha256"] = _digest(spec)
    return spec
