"""Frozen deterministic baseline specification for ES/NQ ORB + FVG research."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Dict


BASELINE_SPEC: Dict[str, Any] = {
    "spec_version": "orb_fvg_futures_baseline_v1",
    "status": "frozen_before_historical_results",
    "research_only": True,
    "broker_execution_enabled": False,
    "instruments": {
        "ES": {"tick_size": 0.25, "tick_value_usd": 12.50, "point_value_usd": 50.0},
        "NQ": {"tick_size": 0.25, "tick_value_usd": 5.00, "point_value_usd": 20.0},
    },
    "data": {
        "base_resolution": "1min",
        "required_identity": "exact_expiring_contract",
        "timestamp": "UTC nanoseconds converted with America/New_York IANA rules",
        "session": "CME Globex schedule from provider; signals restricted to US RTH",
        "roll_rule": (
            "At each session open choose between the nearest two unexpired quarterly contracts using only "
            "the prior completed session: roll for the next session when deferred RTH volume exceeds front "
            "RTH volume. Never switch intraday; record both volumes and selected contract."
        ),
        "forbidden": ["Yahoo continuous symbols", "back-adjusted synthetic prices", "SPY/QQQ substitution", "gap filling"],
    },
    "session_rules": {
        "timezone": "America/New_York",
        "rth_open": "09:30:00",
        "opening_range_end_exclusive": "09:45:00",
        "entry_window_end": "11:00:00",
        "forced_exit": "15:55:00",
        "one_trade_per_product_per_session": True,
        "exclude_early_close_or_schedule_mismatch": True,
    },
    "opening_range": {
        "bars": "completed 1-minute bars with starts 09:30 through 09:44 ET",
        "high": "maximum high of those 15 bars",
        "low": "minimum low of those 15 bars",
        "bullish_bias": "09:44 bar close is in top 25% of range and above 09:30 open",
        "bearish_bias": "09:44 bar close is in bottom 25% of range and below 09:30 open",
        "neutral_action": "NO_TRADE",
    },
    "higher_timeframe_confirmation": {
        "source": "five prior completed RTH sessions only",
        "bullish": "all five session highs and lows are nondecreasing",
        "bearish": "all five session highs and lows are nonincreasing",
        "otherwise": "NO_TRADE",
    },
    "volume_confirmation": {
        "metric": "opening-range volume divided by median opening-range volume of prior 20 completed sessions",
        "minimum_ratio": 1.30,
        "insufficient_history": "NO_TRADE",
    },
    "fvg": {
        "construction": "aggregate exact-contract 1-minute bars into ET-aligned completed 5-minute bars",
        "bullish": "bar i low is greater than bar i-2 high by at least one tick",
        "bearish": "bar i high is less than bar i-2 low by at least one tick",
        "confirmation_time": "only after bar i closes; 09:45 through 10:55 ET",
        "direction": "must match opening-range and higher-timeframe bias",
    },
    "entry": {
        "order": "limit at the FVG near edge on the first subsequent 1-minute bar",
        "bullish_near_edge": "FVG upper boundary (bar i low)",
        "bearish_near_edge": "FVG lower boundary (bar i high)",
        "fill": "price must trade through the limit; gap beyond the far edge cancels rather than improves the fill",
        "expiry": "cancel at 11:00 ET",
    },
    "invalidation_and_exit": {
        "pre_fill": "cancel on opposite opening-range break or gap through FVG far edge",
        "stop": "opposite opening-range extreme rounded outward to the tick grid",
        "target": "2.0 times initial risk from actual slipped entry",
        "ambiguous_bar": "stop before target",
        "gap_stop": "observed next bar open",
        "time_exit": "first available price at or after 15:55 ET",
        "overnight_positions": False,
    },
    "costs": {
        "slippage_ticks_per_side": 1,
        "commission_and_fees_round_turn_usd": 5.00,
        "note": "Conservative fixed baseline assumption; replace only by a preregistered observed schedule, never by outcome tuning.",
    },
    "funded_account_research_constraints": {
        "reference_balance_usd": 50000,
        "max_initial_risk_usd": 500,
        "max_daily_loss_usd": 1000,
        "max_trailing_drawdown_usd": 2000,
        "max_contracts": 1,
        "reject_if_stop_plus_costs_exceeds_risk_limit": True,
        "no_position_scaling_or_martingale": True,
    },
    "validation": {
        "split": "chronological 50% development, 25% validation, 25% untouched holdout",
        "purge": "one full trading session between partitions",
        "walk_forward": "expanding development window; fixed rules; no holdout access during selection",
        "minimum_total_trades": 100,
        "minimum_holdout_trades": 30,
        "required_gates": [
            "positive validation and holdout net expectancy",
            "holdout moving-block-bootstrap 95% expectancy interval lower bound above zero",
            "holdout profit factor at least 1.20",
            "positive expectancy under two ticks slippage per side and higher fees",
            "no single trade or session contributes more than 20% of net profit",
            "independent trade-ledger reproduction matches exactly",
        ],
    },
}


def build_orb_fvg_spec() -> Dict[str, Any]:
    payload = deepcopy(BASELINE_SPEC)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload["spec_sha256"] = hashlib.sha256(canonical).hexdigest()
    return payload
