"""Preregistered, research-only ES/NQ candidates derived from knowledge hypotheses.

These specifications are frozen before any candidate backtest. The knowledge
library motivates hypotheses only; it is never called by the execution engine.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any


COMMON: dict[str, Any] = {
    "status": "preregistered_unbacktested",
    "frozen_at": "2026-10-25T00:00:00-04:00",
    "research_only": True,
    "broker_execution_enabled": False,
    "instruments": {
        "ES": {"tick_size": 0.25, "tick_value_usd": 12.50, "point_value_usd": 50.0},
        "NQ": {"tick_size": 0.25, "tick_value_usd": 5.00, "point_value_usd": 20.0},
    },
    "data": {
        "resolution": "admitted exact-contract 1-minute bars",
        "timezone": "America/New_York",
        "session": "09:30:00-16:00:00 ET RTH",
        "excluded": ["roll sessions", "early closes", "sessions failing admission", "fabricated gap fills"],
        "warmup": "20 prior admitted same-product, same-contract-eligible RTH sessions",
    },
    "execution": {
        "entry": "market at next observed 1-minute open after signal, adverse one-tick slippage",
        "stop_or_target_same_bar": "stop first",
        "gap_through_stop": "next observed 1-minute open plus adverse one-tick slippage",
        "forced_exit": "first observed 1-minute open at or after 15:55:00 ET with adverse one-tick slippage",
        "commission_and_fees_round_turn_usd": 5.00,
        "max_contracts": 1,
        "max_initial_risk_including_costs_usd": 500.00,
        "max_daily_loss_usd": 1000.00,
        "max_trailing_drawdown_usd": 2000.00,
        "one_trade_per_product_per_session": True,
    },
    "validation": {
        "split": "chronological 50/25/25 with one-session purge gaps",
        "selection": "development and validation only; holdout remains sealed until candidate selection",
        "optimization": "none",
        "minimum_total_trades": 100,
        "minimum_holdout_trades": 30,
    },
}


_CANDIDATES: list[dict[str, Any]] = [
    {
        **COMMON,
        "candidate_id": "prior-session-polarity-retest-v1",
        "knowledge_hypothesis": ["CONCEPT.SR_ROLE_REVERSAL.001", "CONCEPT.VOLUME_CONFIRMATION.001"],
        "reference": "prior admitted RTH session high for long and low for short, from the same exact contract",
        "signal_window": "completed ET-aligned 5-minute bars ending 09:50 through 11:00 ET",
        "breakout": "close at least one tick beyond the reference and bar volume >= 1.30 times the median volume of the same clock-time bar over the prior 20 eligible sessions",
        "retest": "within the next six completed 5-minute bars, low <= prior high and close >= prior high for long; high >= prior low and close <= prior low for short",
        "entry": "next 1-minute open after the retest bar",
        "stop": "one tick beyond the retest bar low for long or high for short",
        "target": "2.0R from slipped entry, where R is slipped entry to stop",
        "invalidation": "no retest within six bars, opposing reference break, entry after 11:30 ET, or risk constraint failure",
    },
    {
        **COMMON,
        "candidate_id": "opening-range-contraction-volume-breakout-v1",
        "knowledge_hypothesis": ["CONCEPT.VCP.001", "CONCEPT.VOLUME_CONFIRMATION.001"],
        "reference": "opening-range high and low from 1-minute bars starting 09:30 through 09:59 ET",
        "signal_window": "completed ET-aligned 5-minute bars ending 10:05 through 11:30 ET",
        "contraction": "the three immediately preceding completed 5-minute true ranges are strictly decreasing and the third is <= 0.60 times the first",
        "breakout": "close at least one tick beyond the opening range and bar volume >= 1.50 times the median volume of the same clock-time bar over the prior 20 eligible sessions",
        "entry": "next 1-minute open after the breakout bar",
        "stop": "one tick beyond the opposite extreme of the breakout 5-minute bar",
        "target": "2.0R from slipped entry, where R is slipped entry to stop",
        "invalidation": "both opening-range sides breached before entry, entry after 11:30 ET, or risk constraint failure",
    },
    {
        **COMMON,
        "candidate_id": "prior-session-failed-breakout-v1",
        "knowledge_hypothesis": ["CONCEPT.REFERENCE_POINTS.001", "CONCEPT.VOLUME_CONFIRMATION.001"],
        "reference": "prior admitted RTH session high and low from the same exact contract",
        "signal_window": "completed ET-aligned 5-minute bars ending 09:50 through 11:30 ET",
        "failed_breakout": "bar trades at least one tick beyond a reference then closes at least one tick back inside it",
        "volume": "failure-bar volume >= 1.30 times the median volume of the same clock-time bar over the prior 20 eligible sessions",
        "entry": "next 1-minute open, short after failed high break or long after failed low break",
        "stop": "one tick beyond the failure bar extreme",
        "target": "2.0R from slipped entry, where R is slipped entry to stop",
        "invalidation": "same bar fails both references, entry after 11:30 ET, or risk constraint failure",
    },
]


def _digest(spec: dict[str, Any]) -> str:
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def build_futures_candidate_specs() -> list[dict[str, Any]]:
    result = []
    for source in _CANDIDATES:
        spec = deepcopy(source)
        spec["spec_sha256"] = _digest(spec)
        result.append(spec)
    return result

