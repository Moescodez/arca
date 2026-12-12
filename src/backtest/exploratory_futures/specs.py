"""Frozen next-generation hypotheses, specified before development replay."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any


COMMON: dict[str, Any] = {
    "status": "frozen_before_next_generation_development_replay",
    "frozen_at": "2026-10-25T00:00:00-04:00",
    "research_only": True,
    "broker_execution_enabled": False,
    "data": {
        "source": "admitted exact-contract ES/NQ 1-minute bars",
        "partition": "development_only_first_50_percent",
        "validation": "SEALED_FOR_CONFIRMATORY_TEST",
        "holdout": "SEALED_NOT_EVALUATED",
        "session": "09:30:00-16:00:00 America/New_York",
        "exclude": ["roll sessions", "early closes", "sessions failing admission"],
    },
    "instruments": {
        "ES": {"tick_size": 0.25, "point_value_usd": 50.0},
        "NQ": {"tick_size": 0.25, "point_value_usd": 20.0},
    },
    "execution": {
        "entry": "next observed 1-minute open after the completed 5-minute signal bar plus one adverse tick",
        "stop_fill": "stop trigger plus one adverse tick; gaps fill at observed open plus one adverse tick",
        "same_bar": "stop before target",
        "forced_exit": "first observed 1-minute open at or after 15:55 ET plus one adverse tick",
        "commission_and_fees_round_turn_usd": 5.0,
        "one_trade_per_product_session": True,
        "max_contracts": 1,
        "max_initial_risk_including_costs_usd": 500.0,
        "max_daily_loss_usd": 1000.0,
        "max_trailing_drawdown_usd": 2000.0,
    },
    "confirmatory_protocol": {
        "parameter_changes_after_development": "forbidden; changes create a new version",
        "validation": "single confirmatory run only after development review",
        "holdout": "not available to this research namespace",
        "minimum_visible_trades": 100,
        "edge_claim": "forbidden without new out-of-sample evidence and independent reproduction",
    },
}


_SPECS = [
    {
        **COMMON,
        "candidate_id": "explore-prior-session-liquidity-sweep-v1",
        "knowledge_basis": ["CONCEPT.REFERENCE_POINTS.001", "CONCEPT.SR_ROLE_REVERSAL.001"],
        "reference": "immediately preceding admitted, non-roll RTH high/low only when its selected contract equals the current contract",
        "signal_window": "completed ET-aligned 5-minute bars ending 09:40 through 11:30 ET",
        "long_signal": "bar low <= prior-session low minus one tick and bar close >= prior-session low plus one tick",
        "short_signal": "bar high >= prior-session high plus one tick and bar close <= prior-session high minus one tick",
        "tie": "if both long and short conditions occur in one bar, reject the bar",
        "entry": "next observed 1-minute open after the first qualifying signal",
        "stop": "one tick beyond the signal-bar extreme",
        "target": "2.0 times entry-to-stop trigger distance",
        "invalidation": "missing same-contract prior session, nonpositive risk, risk-cap failure, or entry after 11:30 ET",
    },
    {
        **COMMON,
        "candidate_id": "explore-opening-range-continuation-v1",
        "knowledge_basis": ["CONCEPT.VOLUME_CONFIRMATION.001", "CONCEPT.MARKET_STRUCTURE.001"],
        "opening_range": "high/low of 1-minute bars starting 09:30 through 09:59 ET",
        "signal_window": "completed ET-aligned 5-minute bars ending 10:05 through 11:30 ET",
        "volume_baseline": "median volume for the identical 5-minute start time over the prior 20 admitted, non-roll sessions using the same selected contract",
        "long_signal": "first bar close >= opening-range high plus one tick with volume >= its baseline",
        "short_signal": "first bar close <= opening-range low minus one tick with volume >= its baseline",
        "tie": "if both directions somehow qualify in one bar, reject the bar",
        "entry": "next observed 1-minute open after the first qualifying signal",
        "stop": "one tick beyond the opposite signal-bar extreme",
        "target": "2.0 times entry-to-stop trigger distance",
        "invalidation": "incomplete opening range, fewer than 20 same-contract volume observations, nonpositive risk, risk-cap failure, or entry after 11:30 ET",
    },
    {
        **COMMON,
        "candidate_id": "explore-vwap-opening-range-reversion-v1",
        "knowledge_basis": ["CONCEPT.REFERENCE_POINTS.001", "CONCEPT.PROBABILISTIC_MINDSET.001"],
        "opening_range": "width from 1-minute bars starting 09:30 through 09:59 ET",
        "vwap": "causal cumulative RTH sum(typical_price*volume)/sum(volume), typical_price=(high+low+close)/3, sampled at each completed 5-minute bar",
        "signal_window": "completed ET-aligned 5-minute bars ending 10:05 through 12:00 ET",
        "long_signal": "bar low <= VWAP minus 0.50 opening-range width and bar close > bar open",
        "short_signal": "bar high >= VWAP plus 0.50 opening-range width and bar close < bar open",
        "tie": "if both directions qualify in one bar, reject the bar",
        "entry": "next observed 1-minute open after the first qualifying signal",
        "stop": "one tick beyond the signal-bar extreme",
        "target": "the signal-time VWAP rounded inward to the tick grid and then held fixed",
        "invalidation": "target not beyond entry in trade direction, incomplete opening range, zero cumulative volume, nonpositive risk, risk-cap failure, or entry after 12:00 ET",
    },
]


def _hash(spec: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_exploratory_specs() -> list[dict[str, Any]]:
    output = []
    for row in _SPECS:
        spec = deepcopy(row)
        spec["spec_sha256"] = _hash(spec)
        output.append(spec)
    return output
