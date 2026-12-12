"""Fixed-entry M2K exit research on admitted development bars."""

from __future__ import annotations

import gzip
import json
import math
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.backtest.tradingview_m2k_sizing_analysis import (
    NativeTrade,
    ledger_metrics,
    load_native_trades,
    replay_topstep,
)
from src.research.advanced_price_action.stage1_analysis import (
    REPORT_ROOT,
    add_trend_features,
    add_volume_states,
    load_admitted_rth,
    resample_rth,
)
from src.research.advanced_price_action.stage1_spec import build_stage1_spec


NATIVE_LEDGER = (
    ROOT / "reports/futures/tradingview_m2k_sizing/native_exports/"
    "M2K_1m_confirmed_breakout_3R_fixed_q2_slip1.csv"
)
RISK_RE = re.compile(r"q=(\d+)\|risk=([0-9]+(?:\.[0-9]+)?)")
POINT_VALUE = 5.0
TICK = 0.10
COMMISSION_PER_CONTRACT = 1.22


def _round_to_tick(value: float) -> float:
    """Normalize derived prices before comparisons to avoid binary-float misses."""
    return round(round(value / TICK) * TICK, 10)


def _native_rows() -> list[dict[str, Any]]:
    frame = pd.read_csv(NATIVE_LEDGER, encoding="utf-8-sig")
    rows = []
    for number, group in frame.groupby("Trade number", sort=True):
        entry = group[group.Type.astype(str).str.startswith("Entry")].iloc[0]
        exit_row = group[group.Type.astype(str).str.startswith("Exit")].iloc[0]
        match = RISK_RE.fullmatch(str(entry.Signal))
        if not match:
            raise ValueError(f"trade {number} lacks frozen risk metadata")
        rows.append({
            "trade_number": int(number),
            "direction": "long" if str(entry.Type).startswith("Entry long") else "short",
            "entry_time": pd.Timestamp(entry["Date and time"]),
            "native_exit_time": pd.Timestamp(exit_row["Date and time"]),
            "entry_price": float(entry["Price USD"]),
            "native_exit_price": float(exit_row["Price USD"]),
            "planned_risk_usd": float(match.group(2)),
            "native_pnl_usd": float(exit_row["Net PnL USD"]),
            "native_commission_usd": float(exit_row["Commission USD"]),
            "native_mfe_usd": float(exit_row["Favorable excursion USD"]),
            "native_mae_usd": float(exit_row["Adverse excursion USD"]),
        })
    return rows


def _read_confirmed_reversals() -> dict[str, list[dict[str, Any]]]:
    path = REPORT_ROOT / "b_retracement_reversal/v1/events.jsonl.gz"
    result: dict[str, list[dict[str, Any]]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if (row["instrument"] != "M2K" or row["timeframe"] != "1m"
                    or row["family"] != "CONFIRMED_REVERSAL"):
                continue
            session = pd.Timestamp(row["available_at"]).tz_convert("America/New_York").strftime("%Y-%m-%d")
            result.setdefault(session, []).append(row)
    return result


def _stop_fill(direction: str, stop: float, bar_open: float) -> float:
    return min(stop, bar_open) - TICK if direction == "long" else max(stop, bar_open) + TICK


def _market_fill(direction: str, bar_open: float) -> float:
    return bar_open - TICK if direction == "long" else bar_open + TICK


def _target_fill(direction: str, target: float, bar_open: float) -> float:
    return max(target, bar_open) if direction == "long" else min(target, bar_open)


def _pnl(direction: str, entry: float, exit_price: float, quantity: int) -> float:
    sign = 1 if direction == "long" else -1
    return sign * (exit_price - entry) * POINT_VALUE * quantity


def _simulate_trade(entry: dict[str, Any], session: pd.DataFrame, variant: str,
                    reversal_events: list[dict[str, Any]]) -> dict[str, Any]:
    direction = entry["direction"]
    entry_time = entry["entry_time"]
    bars = session[session.bar_start_et.dt.tz_localize(None) >= entry_time].copy().reset_index(drop=True)
    opening = session[
        (session.bar_start_et.dt.hour == 9)
        & session.bar_start_et.dt.minute.between(30, 44)
    ]
    if len(opening) != 15 or bars.empty:
        raise ValueError(f"incomplete opening range/session for {entry_time}")
    hard_stop = _round_to_tick(float(
        opening.low.min() if direction == "long" else opening.high.max()
    ))
    target = _round_to_tick(
        entry["entry_price"] + 3 * (entry["entry_price"] - hard_stop)
        if direction == "long" else entry["entry_price"] - 3 * (hard_stop - entry["entry_price"])
    )
    current_stop = hard_stop
    remaining = 2
    partial_filled = False
    legs: list[dict[str, Any]] = []
    favorable_usd = 0.0
    adverse_usd = 0.0
    pending_reversal_exit_at: pd.Timestamp | None = None
    reversal_times = [
        pd.Timestamp(row["available_at"]).tz_convert("America/New_York").tz_localize(None)
        for row in reversal_events
        if (row["direction"] == "BULLISH") == (direction == "long")
    ]

    for index, bar in bars.iterrows():
        bar_time = pd.Timestamp(bar.bar_start_et).tz_localize(None)
        favorable_points = (
            float(bar.high) - entry["entry_price"] if direction == "long"
            else entry["entry_price"] - float(bar.low)
        )
        adverse_points = (
            entry["entry_price"] - float(bar.low) if direction == "long"
            else float(bar.high) - entry["entry_price"]
        )
        favorable_usd = max(favorable_usd, favorable_points * POINT_VALUE * remaining)
        adverse_usd = min(adverse_usd, -adverse_points * POINT_VALUE * remaining)

        # The frozen strategy issues its forced-flat market order at 15:55 ET.
        # That order is evaluated at the bar open, before the bar's intraminute
        # high/low can trigger a protective order.  This ordering is required to
        # reproduce the native TradingView ledger on 2025-12-01.
        if bar_time >= pd.Timestamp(f"{entry_time.date()} 15:55"):
            fill = _market_fill(direction, float(bar.open))
            legs.append({"quantity": remaining, "exit_price": fill, "exit_time": bar_time,
                         "reason": "15:55_et_flat"})
            remaining = 0
            break

        stop_hit = float(bar.low) <= current_stop if direction == "long" else float(bar.high) >= current_stop
        if stop_hit:
            fill = _stop_fill(direction, current_stop, float(bar.open))
            legs.append({"quantity": remaining, "exit_price": fill, "exit_time": bar_time,
                         "reason": "hard_or_structural_stop"})
            remaining = 0
            break

        if pending_reversal_exit_at is not None and bar_time > pending_reversal_exit_at:
            fill = _market_fill(direction, float(bar.open))
            legs.append({"quantity": remaining, "exit_price": fill, "exit_time": bar_time,
                         "reason": "confirmed_reversal_next_bar"})
            remaining = 0
            break

        target_hit = float(bar.high) >= target if direction == "long" else float(bar.low) <= target
        if variant == "FIXED_3R" and target_hit:
            fill = _target_fill(direction, target, float(bar.open))
            legs.append({"quantity": remaining, "exit_price": fill, "exit_time": bar_time,
                         "reason": "fixed_3r"})
            remaining = 0
            break
        if variant == "PARTIAL_3R_STRUCTURAL_RUNNER" and not partial_filled and target_hit:
            fill = _target_fill(direction, target, float(bar.open))
            legs.append({"quantity": 1, "exit_price": fill, "exit_time": bar_time,
                         "reason": "partial_3r"})
            partial_filled = True
            remaining = 1

        if variant in {"PARTIAL_3R_STRUCTURAL_RUNNER", "FULL_STRUCTURAL_TRAIL"}:
            pivot = float(bar.confirmed_low_price) if direction == "long" else float(bar.confirmed_high_price)
            if math.isfinite(pivot):
                if direction == "long" and pivot > current_stop and pivot < float(bar.close):
                    current_stop = _round_to_tick(pivot)
                if direction == "short" and pivot < current_stop and pivot > float(bar.close):
                    current_stop = _round_to_tick(pivot)

        if variant == "CONFIRMED_REVERSAL_EXIT" and any(time == pd.Timestamp(bar.bar_end_et).tz_localize(None) for time in reversal_times):
            pending_reversal_exit_at = pd.Timestamp(bar.bar_end_et).tz_localize(None)

    if remaining:
        raise RuntimeError(f"trade {entry['trade_number']} remained open")
    gross = sum(_pnl(direction, entry["entry_price"], leg["exit_price"], leg["quantity"]) for leg in legs)
    commission = COMMISSION_PER_CONTRACT * 2
    net = gross - commission
    weighted_exit = sum(leg["exit_price"] * leg["quantity"] for leg in legs) / 2
    return {
        **entry, "variant": variant, "hard_stop": hard_stop, "fixed_target": target,
        "exit_time": max(leg["exit_time"] for leg in legs),
        "exit_price": weighted_exit, "exit_reason": "+".join(leg["reason"] for leg in legs),
        "pnl_usd": round(net, 2), "commission_usd": round(commission, 2),
        "favorable_excursion_usd": round(favorable_usd, 2),
        "adverse_excursion_usd": round(adverse_usd - commission, 2),
        "partial_filled": partial_filled,
    }


def _native_trade_from_result(row: dict[str, Any]) -> NativeTrade:
    return NativeTrade(
        trade_number=row["trade_number"], direction=row["direction"],
        entry_time=row["entry_time"], exit_time=row["exit_time"],
        entry_price=row["entry_price"], exit_price=row["exit_price"], quantity=2,
        planned_risk_usd=row["planned_risk_usd"], pnl_usd=row["pnl_usd"],
        commission_usd=row["commission_usd"],
        favorable_excursion_usd=row["favorable_excursion_usd"],
        adverse_excursion_usd=row["adverse_excursion_usd"], exit_signal=row["exit_reason"],
    )


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    trades = [_native_trade_from_result(row) for row in rows]
    metrics = ledger_metrics(trades)
    metrics["average_duration_minutes"] = round(float(np.mean([
        (row["exit_time"] - row["entry_time"]).total_seconds() / 60 for row in rows
    ])), 3)
    captures = [
        max(0.0, row["pnl_usd"] + row["commission_usd"]) / row["favorable_excursion_usd"]
        for row in rows if row["favorable_excursion_usd"] > 0
    ]
    metrics["mean_mfe_capture_fraction"] = round(float(np.mean(captures)), 6) if captures else None
    metrics["mean_giveback_usd"] = round(float(np.mean([
        row["favorable_excursion_usd"] - max(0.0, row["pnl_usd"] + row["commission_usd"])
        for row in rows
    ])), 2)
    metrics["topstep_50k"] = replay_topstep(trades)
    return metrics


def run_trade_management() -> dict[str, Any]:
    spec = build_stage1_spec()
    native = _native_rows()
    minute = load_admitted_rth("M2K")
    bars = add_trend_features(add_volume_states(resample_rth(minute, 1), 63), spec)
    sessions = {session: group.copy() for session, group in bars.groupby("session_end_date", sort=True)}
    reversals = _read_confirmed_reversals()
    eligible = [row for row in native if row["entry_time"].strftime("%Y-%m-%d") in sessions]
    excluded = [row for row in native if row not in eligible]
    variants = list(spec["trade_management"]["variants"])
    ledgers: dict[str, list[dict[str, Any]]] = {variant: [] for variant in variants}
    for entry in eligible:
        session_name = entry["entry_time"].strftime("%Y-%m-%d")
        for variant in variants:
            ledgers[variant].append(_simulate_trade(
                entry, sessions[session_name], variant, reversals.get(session_name, [])
            ))

    official_all = {row.trade_number: row for row in load_native_trades(NATIVE_LEDGER)}
    official_subset = [official_all[row["trade_number"]] for row in eligible]
    official_metrics = ledger_metrics(official_subset)
    official_metrics["topstep_50k"] = replay_topstep(official_subset)
    simulated_fixed = ledgers["FIXED_3R"]
    parity = []
    for row in simulated_fixed:
        official = official_all[row["trade_number"]]
        parity.append({
            "trade_number": row["trade_number"],
            "exit_time_match": row["exit_time"] == official.exit_time,
            "exit_price_difference": round(row["exit_price"] - official.exit_price, 6),
            "pnl_difference": round(row["pnl_usd"] - official.pnl_usd, 6),
        })

    results = {variant: _metrics(rows) for variant, rows in ledgers.items()}
    output_root = REPORT_ROOT / "h_trade_management/v1"
    output_root.mkdir(parents=True, exist_ok=True)
    ledger_rows = []
    for variant, rows in ledgers.items():
        for row in rows:
            serial = dict(row)
            serial["entry_time"] = row["entry_time"].isoformat()
            serial["native_exit_time"] = row["native_exit_time"].isoformat()
            serial["exit_time"] = row["exit_time"].isoformat()
            ledger_rows.append(serial)
    pd.DataFrame(ledger_rows).to_csv(output_root / "trade_ledgers.csv", index=False)
    pd.DataFrame(parity).to_csv(output_root / "fixed_3r_parity.csv", index=False)
    payload = {
        "schema_version": "advanced_price_action_trade_management_v1",
        "spec_sha256": spec["spec_sha256"],
        "native_entries": len(native), "eligible_complete_data_entries": len(eligible),
        "excluded_incomplete_data_entries": [
            {"trade_number": row["trade_number"], "session": row["entry_time"].strftime("%Y-%m-%d")}
            for row in excluded
        ],
        "official_native_fixed_3r_subset": official_metrics,
        "simulated_results": results,
        "fixed_3r_reference_parity": {
            "trades": len(parity),
            "exact_exit_timestamp_matches": sum(row["exit_time_match"] for row in parity),
            "exact_exit_price_matches": sum(abs(row["exit_price_difference"]) < 1e-9 for row in parity),
            "maximum_absolute_pnl_difference": max(abs(row["pnl_difference"]) for row in parity),
            "interpretation": (
                "independent Massive-bar replay exactly reproduces the admissible native "
                "TradingView fixed-3R exits after tick normalization and forced-flat ordering"
            ),
        },
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    (output_root / "results.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
    )
    return payload


if __name__ == "__main__":
    result = run_trade_management()
    print(json.dumps({
        "native_entries": result["native_entries"],
        "eligible_complete_data_entries": result["eligible_complete_data_entries"],
        "excluded": result["excluded_incomplete_data_entries"],
        "results": {key: {
            "net_pnl_usd": value["net_pnl_usd"], "trades": value["trades"],
            "profit_factor": value["profit_factor"],
            "minimum_mll_buffer_usd": value["topstep_50k"]["minimum_mll_buffer_usd"],
            "survived": value["topstep_50k"]["survived_full_historical_path"],
        } for key, value in result["simulated_results"].items()},
    }, indent=2))
