"""Frozen M2K fixed/adaptive sizing comparison manifest."""

from __future__ import annotations

import hashlib
import json
from itertools import product
from typing import Any


FROZEN_AT = "2026-10-26T00:30:00-04:00"
DEVELOPMENT_PARTITION = "development_only_2025-03-17_2026-01-02; validation_and_holdout_sealed"
FAMILIES = (("confirmed-breakout", 1), ("breakout-retest", 5))
SIZING_POLICIES = (("fixed-q1", 1), ("fixed-q2", 2), ("fixed-q5", 5), ("fixed-q10", 10), ("adaptive-250", None))
SLIPPAGE_TIERS = (1, 2, 3)
PERFORMANCE_PERIODS = (
    ("early", "2025-03-17", "2025-06-20"),
    ("middle", "2025-06-21", "2025-09-26"),
    ("late", "2025-09-27", "2026-01-02"),
)


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_specs() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for (family, minutes), (policy, quantity), slippage in product(
        FAMILIES, SIZING_POLICIES, SLIPPAGE_TIERS
    ):
        adaptive = policy == "adaptive-250"
        spec: dict[str, Any] = {
            "version": "tradingview-m2k-sizing-v1",
            "frozen_at": FROZEN_AT,
            "strategy_id": f"tv-m2k-{minutes}m-{family}-3r-{policy}-slip{slippage}-v1",
            "symbol": "CME_MINI:M2K1!",
            "native_contract": "M2K",
            "provider": "TradingView Premium native Strategy Tester / Deep Backtesting",
            "entry_timeframe_minutes": minutes,
            "entry_family": family,
            "target_r": 3,
            "sizing_policy": "adaptive_planned_risk" if adaptive else "fixed_quantity",
            "fixed_quantity": quantity,
            "adaptive_planned_risk_usd": 250.0 if adaptive else None,
            "adaptive_quantity_range": [1, 10] if adaptive else None,
            "adaptive_rule": (
                "floor(250 / modeled_per_contract_risk), capped at 10; skip below 1"
                if adaptive else None
            ),
            "maximum_initial_risk_usd": 500.0,
            "session_loss_limit_usd": 1000.0,
            "total_slippage_ticks_per_side": slippage,
            "round_turn_cost_usd_per_contract": 1.22,
            "tick_size_points": 0.10,
            "point_value_usd": 5.0,
            "tick_value_usd": 0.50,
            "development_dates": ["2025-03-17", "2026-01-02"],
            "performance_periods": [list(period) for period in PERFORMANCE_PERIODS],
            "opening_range_et": ["09:30", "09:45"],
            "entry_cutoff_et": "11:00",
            "forced_flat_et": "15:55",
            "excluded_roll_sessions": ["2025-03-19", "2025-06-17", "2025-09-16", "2025-12-16"],
            "excluded_early_close_sessions": ["2025-07-03", "2025-07-04", "2025-11-28", "2025-12-24"],
            "excluded_cash_closed_sessions": [
                "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
                "2025-09-01", "2025-11-27", "2025-12-25", "2026-01-01",
            ],
            "topstep_account": {
                "type": "50K Trading Combine",
                "initial_mll_usd": 2000.0,
                "profit_target_usd": 3000.0,
                "consistency_limit": 0.55,
                "maximum_micros": 50,
            },
            "validation_and_holdout_accessed": False,
            "broker_execution_enabled": False,
        }
        spec["spec_sha256"] = _hash(spec)
        rows.append(spec)
    return rows
