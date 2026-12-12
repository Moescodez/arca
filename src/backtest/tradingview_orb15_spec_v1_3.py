"""Holiday-corrected TradingView ORB15/micro experiment manifest."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from itertools import product
from typing import Any


FROZEN_AT = "2026-10-25T19:30:00-04:00"
DEVELOPMENT_PARTITION = "development_only_2025-03-17_2026-01-02; validation_and_holdout_sealed"
EXCLUDED_ROLL_SESSIONS = ["2025-03-19", "2025-06-17", "2025-09-16", "2025-12-16"]
EXCLUDED_EARLY_CLOSE_SESSIONS = ["2025-07-03", "2025-07-04", "2025-11-28", "2025-12-24"]
CASH_CLOSED_SESSIONS = [
    "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-11-27", "2025-12-25", "2026-01-01",
]

COMMON: dict[str, Any] = {
    "version": "tradingview-orb15-futures-v1.3-cash-calendar-corrected",
    "frozen_at": FROZEN_AT,
    "research_only": True,
    "broker_execution_enabled": False,
    "provider": "TradingView native Strategy Tester",
    "symbols": ["CME_MINI:ES1!", "CME_MINI:NQ1!", "CME_MINI:RTY1!"],
    "development_dates": ["2025-03-17", "2026-01-02"],
    "excluded_roll_sessions": EXCLUDED_ROLL_SESSIONS,
    "excluded_early_close_sessions": EXCLUDED_EARLY_CLOSE_SESSIONS,
    "excluded_cash_closed_sessions": CASH_CLOSED_SESSIONS,
    "cash_calendar_policy": "09:30 ET opening range requires a regular NYSE core cash session",
    "calendar_sources": [
        "https://www.nyse.com/markets/hours-calendars",
        "https://www.cmegroup.com/trading-hours.html",
    ],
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
            "strategy_id": f"tv-orb15-{product_code.lower()}-{minutes}m-{family}-{target_r}r-v1_3",
            "symbol": symbol,
            "entry_timeframe_minutes": minutes,
            "entry_family": family,
            "target_r": target_r,
        })
        spec["spec_sha256"] = _hash(spec)
        rows.append(spec)
    return rows


def build_micro_specs() -> list[dict[str, Any]]:
    candidates = (
        ("CME_MINI:M2K1!", "breakout-retest", 3),
        ("CME_MINI:MNQ1!", "orb-fvg", 3),
        ("CME_MINI:MES1!", "breakout-retest", 3),
    )
    rows: list[dict[str, Any]] = []
    for symbol, family, target_r in candidates:
        for quantity in (1, 2, 5, 10):
            spec = deepcopy(COMMON)
            code = symbol.split(":", 1)[1].replace("1!", "")
            spec.update({
                "strategy_id": f"tv-orb15-{code.lower()}-5m-{family}-{target_r}r-q{quantity}-v1_3",
                "symbol": symbol,
                "entry_timeframe_minutes": 5,
                "entry_family": family,
                "target_r": target_r,
                "contracts": quantity,
                "round_turn_cost_usd_per_contract": 1.22,
                "entry_confirmation": "none",
            })
            spec["spec_sha256"] = _hash(spec)
            rows.append(spec)
    return rows


def build_micro_stress_specs() -> list[dict[str, Any]]:
    """Preregister native M2K q10 full replays at adverse fill stresses."""
    rows: list[dict[str, Any]] = []
    for total_slippage_ticks in (2, 3):
        spec = deepcopy(COMMON)
        spec.update({
            "strategy_id": (
                "tv-orb15-m2k-5m-breakout-retest-3r-q10-"
                f"slippage-{total_slippage_ticks}-ticks-v1_3"
            ),
            "symbol": "CME_MINI:M2K1!",
            "entry_timeframe_minutes": 5,
            "entry_family": "breakout-retest",
            "target_r": 3,
            "contracts": 10,
            "round_turn_cost_usd_per_contract": 1.22,
            "entry_confirmation": "none",
            "total_slippage_ticks_per_order": total_slippage_ticks,
            "stress_kind": "full_native_strategy_replay",
        })
        spec["spec_sha256"] = _hash(spec)
        rows.append(spec)
    return rows


def build_mini_stress_specs() -> list[dict[str, Any]]:
    """Preregister holiday-corrected full stress replays for the RTY leaders."""
    rows: list[dict[str, Any]] = []
    candidates = ((1, "confirmed-breakout"), (5, "breakout-retest"))
    for minutes, family in candidates:
        for total_slippage_ticks in (2, 3):
            spec = deepcopy(COMMON)
            spec.update({
                "strategy_id": (
                    f"tv-orb15-rty-{minutes}m-{family}-3r-"
                    f"slippage-{total_slippage_ticks}-ticks-v1_3"
                ),
                "symbol": "CME_MINI:RTY1!",
                "entry_timeframe_minutes": minutes,
                "entry_family": family,
                "target_r": 3,
                "contracts": 1,
                "round_turn_cost_usd_per_contract": 5.0,
                "entry_confirmation": "none",
                "total_slippage_ticks_per_order": total_slippage_ticks,
                "stress_kind": "full_native_strategy_replay",
            })
            spec["spec_sha256"] = _hash(spec)
            rows.append(spec)
    return rows


def build_indicator_specs() -> list[dict[str, Any]]:
    confirmations = (
        ("baseline", "none", {}),
        ("session-vwap", "session-vwap", {"price_alignment": "directional at decision close"}),
        ("or-relative-volume", "or-relative-volume", {
            "threshold": 1.5,
            "baseline": "mean of previous 20 admitted development-session 09:30-09:45 volumes",
            "warmup": "no signal until 20 prior admitted observations",
        }),
        ("ema-cloud-trend", "ema-cloud-trend", {
            "evidence": "authenticated TradingView settings dialog; source code unavailable",
            "ma_type": "EMA",
            "source": "hl2",
            "visible_clouds": [[8, 9], [5, 12], [34, 50]],
            "hidden_clouds": [[72, 89], [180, 200]],
            "offset": 0,
            "long": "all visible short EMAs above long EMAs and close above all six",
            "short": "all visible short EMAs below long EMAs and close below all six",
            "parity_claim": False,
        }),
    )
    rows: list[dict[str, Any]] = []
    instruments = (
        ("CME_MINI:RTY1!", "rty", 1, 5.0),
        ("CME_MINI:M2K1!", "m2k", 10, 1.22),
    )
    for symbol, code, quantity, round_turn_cost in instruments:
        for name, confirmation, detail in confirmations:
            spec = deepcopy(COMMON)
            spec.update({
                "strategy_id": (
                    f"tv-orb15-{code}-5m-breakout-retest-3r-"
                    f"q{quantity}-{name}-v1_3"
                ),
                "symbol": symbol,
                "entry_timeframe_minutes": 5,
                "entry_family": "breakout-retest",
                "target_r": 3,
                "contracts": quantity,
                "round_turn_cost_usd_per_contract": round_turn_cost,
                "entry_confirmation": confirmation,
                "confirmation_detail": detail,
            })
            spec["spec_sha256"] = _hash(spec)
            rows.append(spec)
    return rows

