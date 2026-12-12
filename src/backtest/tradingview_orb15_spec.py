"""Frozen TradingView ORB15 futures experiment manifest (research only)."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from itertools import product
from typing import Any


FROZEN_AT = "2026-10-25T18:40:00-04:00"
DEVELOPMENT_PARTITION = "development_only_2025-03-17_2026-01-02; validation_and_holdout_sealed"
EXCLUDED_ROLL_SESSIONS = ["2025-03-19", "2025-06-17", "2025-09-16", "2025-12-16"]
EXCLUDED_EARLY_CLOSE_SESSIONS = ["2025-07-03", "2025-07-04", "2025-11-28", "2025-12-24"]

COMMON: dict[str, Any] = {
    "version": "tradingview-orb15-futures-v1.2",
    "frozen_at": FROZEN_AT,
    "research_only": True,
    "broker_execution_enabled": False,
    "provider": "TradingView native Strategy Tester",
    "symbols": ["CME_MINI:ES1!", "CME_MINI:NQ1!", "CME_MINI:RTY1!"],
    "development_dates": ["2025-03-17", "2026-01-02"],
    "excluded_roll_sessions": EXCLUDED_ROLL_SESSIONS,
    "excluded_early_close_sessions": EXCLUDED_EARLY_CLOSE_SESSIONS,
    "opening_range": "09:30:00 <= bar open < 09:45:00 America/New_York",
    "entry_cutoff": "next execution strictly before 11:00:00 America/New_York",
    "forced_flat": "market order submitted on bar ending 15:55 ET for next-open fill",
    "position": "one contract; one consumed opportunity and at most one fill per market/session",
    "stop": "opposite opening-range boundary",
    "risk": {"max_initial_risk_usd": 500.0, "session_loss_limit_usd": 1000.0},
    "costs": {
        "commission_usd_per_contract_per_order": 2.50,
        "baseline_slippage_ticks_per_order": 1,
        "stress_total_slippage_ticks_per_order": [2, 3],
    },
    "engine": {
        "pine": "v6",
        "emulator_margin_percent": 5,
        "emulator_margin_note": "avoids false insufficient-notional rejections; economic risk remains capped separately",
        "process_orders_on_close": False,
        "calc_on_order_fills": True,
        "use_bar_magnifier": True,
        "same_bar_stop_target": "TradingView broker emulator / Bar Magnifier path",
    },
    "ambiguities": {
        "equal_boundary_close": "not a breakout or confirmed retest",
        "breakout_entry": "market order after completed signal; historical fill at next bar open",
        "retest": "subsequent bar must touch boundary and close strictly on breakout side",
        "retest_expiry": "30 minutes after breakout confirmation; opposite OR close invalidates",
        "fvg": "strict three-candle gap; bullish low[0] > high[2], bearish high[0] < low[2]",
        "fvg_order": "midpoint limit activated only after third candle close; expires after 15 minutes",
        "opportunity_consumption": "first qualified order, risk rejection, expiry, or invalidation consumes the session opportunity",
    },
}


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_specs() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for symbol, minutes, family, target_r in product(
        COMMON["symbols"], (1, 5),
        ("confirmed-breakout", "breakout-retest", "orb-fvg"), (2, 3),
    ):
        spec = deepcopy(COMMON)
        product_code = symbol.split(":", 1)[1].replace("1!", "")
        spec.update({
            "strategy_id": f"tv-orb15-{product_code.lower()}-{minutes}m-{family}-{target_r}r-v1_2",
            "symbol": symbol,
            "entry_timeframe_minutes": minutes,
            "entry_family": family,
            "target_r": target_r,
        })
        spec["spec_sha256"] = _hash(spec)
        rows.append(spec)
    return rows

