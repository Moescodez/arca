"""Independent diagnostics for the frozen TradingView ORB15 experiment.

This module intentionally reads the admitted Massive minute bars rather than
TradingView output.  It is a diagnostic cross-check, not a substitute for the
native TradingView Deep Backtesting results.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT
from src.backtest.futures_admission import REPORT_ROOT


TZ = "America/New_York"
DEVELOPMENT_START = "2025-03-17"
DEVELOPMENT_END = "2026-01-02"
EXCLUDED_SESSIONS = {
    "2025-03-19": "causal_roll_boundary",
    "2025-06-17": "causal_roll_boundary",
    "2025-09-16": "causal_roll_boundary",
    "2025-12-16": "causal_roll_boundary",
    "2025-07-03": "registered_early_close_exclusion",
    "2025-07-04": "registered_early_close_exclusion",
    "2025-11-28": "registered_early_close_exclusion",
    "2025-12-24": "registered_early_close_exclusion",
}


def _load_admitted_rth(product: str) -> tuple[pd.DataFrame, list[str]]:
    frame = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True)
    frame["timestamp_et"] = frame["timestamp_utc"].dt.tz_convert(TZ)
    frame["local_date"] = frame["timestamp_et"].dt.strftime("%Y-%m-%d")
    frame["clock"] = frame["timestamp_et"].dt.strftime("%H:%M")

    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    admitted = set(
        quality.loc[quality["admitted"].astype(bool), "session_end_date"].astype(str)
    )
    sessions = sorted(
        session
        for session in admitted
        if DEVELOPMENT_START <= session <= DEVELOPMENT_END
        and session not in EXCLUDED_SESSIONS
    )
    mask = (
        frame["session_end_date"].astype(str).isin(sessions)
        & (frame["local_date"] == frame["session_end_date"].astype(str))
        & (frame["clock"] >= "09:30")
        & (frame["clock"] < "16:00")
    )
    return frame.loc[mask].copy(), sessions


def _bars_for_timeframe(session: pd.DataFrame, timeframe_minutes: int) -> pd.DataFrame:
    if timeframe_minutes == 1:
        return session.set_index("timestamp_et").sort_index()
    if timeframe_minutes != 5:
        raise ValueError("the registered matrix permits only 1-minute or 5-minute entries")
    return (
        session.set_index("timestamp_et")
        .sort_index()
        .resample("5min", origin="start_day")
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .dropna()
    )


def scan_confirmed_breakout(
    product: str = "NQ",
    timeframe_minutes: int = 1,
    max_risk_usd: float = 500.0,
    slippage_ticks_per_side: int = 1,
    initial_capital: float = 50_000.0,
    emulator_margin_percent: float = 5.0,
) -> dict[str, Any]:
    """Reproduce the first-opportunity funnel for confirmed breakout.

    Risk follows the frozen Pine pre-order estimate: signal close to the
    opposite opening-range boundary, plus two adverse slippage sides and the
    $5 round-turn commission assumption.  The market order itself would fill
    on the following bar in TradingView.
    """

    specs = {
        "ES": {"tick": 0.25, "point_value": 50.0},
        "NQ": {"tick": 0.25, "point_value": 20.0},
        "RTY": {"tick": 0.10, "point_value": 50.0},
    }
    if product not in specs:
        raise ValueError(f"unsupported product: {product}")
    tick = specs[product]["tick"]
    point_value = specs[product]["point_value"]
    frame, sessions = _load_admitted_rth(product)

    details: list[dict[str, Any]] = []
    incomplete_opening_ranges = 0
    eligible_signal_count = 0
    total_in_window_breakout_bars = 0
    entry_window_exclusions = 0
    no_breakout_sessions = 0
    risk_cap_rejections = 0
    emulator_margin_rejections = 0
    accepted_orders = 0
    risks: list[float] = []
    margins: list[float] = []

    expected_or_bars = 15 // timeframe_minutes
    for session_date in sessions:
        minute_session = frame.loc[
            frame["session_end_date"].astype(str) == session_date
        ]
        bars = _bars_for_timeframe(minute_session, timeframe_minutes)
        clock = bars.index.strftime("%H:%M")
        opening = bars.loc[(clock >= "09:30") & (clock < "09:45")]
        if len(opening) != expected_or_bars:
            incomplete_opening_ranges += 1
            details.append(
                {"session": session_date, "disposition": "incomplete_opening_range"}
            )
            continue

        opening_high = float(opening["high"].max())
        opening_low = float(opening["low"].min())
        in_window = bars.loc[(clock >= "09:45") & (clock < "11:00")]
        breakout = in_window.loc[
            (in_window["close"] > opening_high) | (in_window["close"] < opening_low)
        ]
        total_in_window_breakout_bars += len(breakout)
        if breakout.empty:
            after_cutoff = bars.loc[(clock >= "11:00") & (clock < "16:00")]
            late = after_cutoff.loc[
                (after_cutoff["close"] > opening_high)
                | (after_cutoff["close"] < opening_low)
            ]
            if late.empty:
                no_breakout_sessions += 1
                disposition = "no_breakout"
            else:
                entry_window_exclusions += 1
                disposition = "first_breakout_after_11_00_et"
            details.append({"session": session_date, "disposition": disposition})
            continue

        signal = breakout.iloc[0]
        direction = "long" if signal["close"] > opening_high else "short"
        stop = opening_low if direction == "long" else opening_high
        risk = (
            abs(float(signal["close"]) - stop) * point_value
            + 2.0 * slippage_ticks_per_side * tick * point_value
            + 5.0
        )
        margin = float(signal["close"]) * point_value * emulator_margin_percent / 100.0
        eligible_signal_count += 1
        risks.append(risk)
        margins.append(margin)

        if risk > max_risk_usd:
            disposition = "risk_cap_rejection"
            risk_cap_rejections += 1
        elif margin > initial_capital:
            disposition = "emulator_margin_rejection"
            emulator_margin_rejections += 1
        else:
            disposition = "accepted_order"
            accepted_orders += 1
        details.append(
            {
                "session": session_date,
                "signal_timestamp_et": signal.name.isoformat(),
                "direction": direction,
                "signal_close": float(signal["close"]),
                "opening_range_high": opening_high,
                "opening_range_low": opening_low,
                "modeled_initial_risk_usd": risk,
                "emulator_margin_required_usd": margin,
                "disposition": disposition,
            }
        )

    return {
        "schema_version": "tradingview_orb15_zero_trade_diagnostic_v1",
        "evidence_role": "independent_local_diagnostic_not_native_tradingview",
        "product": product,
        "timeframe_minutes": timeframe_minutes,
        "development_start": DEVELOPMENT_START,
        "development_end": DEVELOPMENT_END,
        "opening_range_et": "09:30-09:45",
        "entry_window_et": "09:45-11:00",
        "admitted_sessions_after_registered_exclusions": len(sessions),
        "incomplete_opening_ranges": incomplete_opening_ranges,
        "eligible_first_breakout_signals": eligible_signal_count,
        "total_in_window_breakout_bars": total_in_window_breakout_bars,
        "entry_window_exclusions": entry_window_exclusions,
        "no_breakout_sessions": no_breakout_sessions,
        "minimum_modeled_initial_risk_usd": min(risks) if risks else None,
        "maximum_modeled_initial_risk_usd": max(risks) if risks else None,
        "risk_cap_usd": max_risk_usd,
        "risk_cap_rejections": risk_cap_rejections,
        "emulator_margin_percent": emulator_margin_percent,
        "minimum_emulator_margin_required_usd": min(margins) if margins else None,
        "maximum_emulator_margin_required_usd": max(margins) if margins else None,
        "emulator_margin_rejections": emulator_margin_rejections,
        "other_rule_based_exclusions": (
            incomplete_opening_ranges + entry_window_exclusions + no_breakout_sessions
        ),
        "accepted_orders": accepted_orders,
        "diagnostic_conclusion": (
            "all eligible first breakouts exceeded the frozen $500 initial-risk cap"
            if eligible_signal_count and risk_cap_rejections == eligible_signal_count
            else "not_all_signals_explained_by_risk_cap"
        ),
        "session_details": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--product", default="NQ")
    parser.add_argument("--timeframe", type=int, default=1, choices=(1, 5))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = scan_confirmed_breakout(args.product, args.timeframe)
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
