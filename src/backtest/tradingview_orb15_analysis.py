"""Verify native ORB15 exports and replay Topstep-style loss limits.

The native TradingView trade ledger remains authoritative for fills and P&L.
This module independently recomputes ledger aggregates, fixed-trade cost
overlays, chronological Maximum Loss Limit paths, and clearly labeled micro
contract rescalings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
REPORT_ROOT = ROOT / "reports/futures/tradingview_orb15"
EXPORT_ROOT = REPORT_ROOT / "native_exports"
MATRIX_RESULTS = REPORT_ROOT / "matrix_results.json"
TOPSTEP_STARTING_BALANCE = 50_000.0
TOPSTEP_INITIAL_ALLOWANCE = 2_000.0
BASELINE_ROUND_TURN_COMMISSION = 5.0
TOPSTEPX_MICRO_ROUND_TURN_COST = 1.22
TICK_VALUE_USD = {"ES": 12.50, "NQ": 5.00, "RTY": 5.00}
MICRO_SYMBOL = {"ES": "MES", "NQ": "MNQ", "RTY": "M2K"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any) -> float:
    if pd.isna(value):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return float(str(value).replace(",", "").replace("−", "-").strip())


@dataclass(frozen=True)
class TradeRecord:
    trade_number: int
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    pnl_usd: float
    adverse_excursion_usd: float
    commission_usd: float


def load_trade_records(path: Path) -> list[TradeRecord]:
    frame = pd.read_csv(path, encoding="utf-8-sig")
    frame["Trade number"] = frame["Trade number"].astype(int)
    rows: list[TradeRecord] = []
    for trade_number, group in frame.groupby("Trade number", sort=True):
        entries = group.loc[group["Type"].astype(str).str.startswith("Entry")]
        exits = group.loc[group["Type"].astype(str).str.startswith("Exit")]
        if len(entries) != 1 or len(exits) != 1:
            raise ValueError(f"trade {trade_number} does not have exactly one entry and exit")
        entry = entries.iloc[0]
        exit_row = exits.iloc[0]
        rows.append(
            TradeRecord(
                trade_number=int(trade_number),
                entry_time=pd.Timestamp(entry["Date and time"]),
                exit_time=pd.Timestamp(exit_row["Date and time"]),
                pnl_usd=_number(exit_row["Net PnL USD"]),
                adverse_excursion_usd=_number(exit_row["Adverse excursion USD"]),
                commission_usd=_number(exit_row["Commission USD"]),
            )
        )
    return sorted(rows, key=lambda trade: (trade.exit_time, trade.trade_number))


def ledger_metrics(records: list[TradeRecord]) -> dict[str, Any]:
    wins = [trade.pnl_usd for trade in records if trade.pnl_usd > 0]
    losses = [trade.pnl_usd for trade in records if trade.pnl_usd < 0]
    breakevens = [trade.pnl_usd for trade in records if trade.pnl_usd == 0]
    net = sum(trade.pnl_usd for trade in records)
    months: dict[str, float] = {}
    for trade in records:
        month = trade.exit_time.strftime("%Y-%m")
        months[month] = months.get(month, 0.0) + trade.pnl_usd
    return {
        "trades": len(records),
        "winners": len(wins),
        "breakevens": len(breakevens),
        # TradingView's displayed profitable count includes the two ledgers'
        # exactly-zero, rounded trade.  Preserve strict wins separately.
        "native_profitable_count_reconciled": len(wins) + len(breakevens),
        "net_pnl_usd": round(net, 2),
        "profit_factor": round(sum(wins) / abs(sum(losses)), 6) if losses else None,
        "expectancy_usd": round(net / len(records), 6) if records else None,
        "active_months": len(months),
        "positive_months": sum(value > 0 for value in months.values()),
        "monthly_pnl_usd": {month: round(value, 2) for month, value in months.items()},
    }


def verify_result(row: dict[str, Any], path: Path) -> dict[str, Any]:
    actual = ledger_metrics(load_trade_records(path))
    checks = {
        "trades": actual["trades"] == row["trades"],
        "native_profitable_count": (
            actual["native_profitable_count_reconciled"] == row["winners"]
        ),
        "net_pnl_usd": abs(actual["net_pnl_usd"] - row["net_pnl_usd"]) < 0.01,
        "profit_factor": (
            row["profit_factor"] is None
            or actual["profit_factor"] is None
            or abs(actual["profit_factor"] - row["profit_factor"]) <= 0.001
        ),
        "expectancy_usd": (
            row["expectancy_usd"] is None
            or abs(actual["expectancy_usd"] - row["expectancy_usd"]) <= 0.01
        ),
    }
    return {
        "status": "verified" if all(checks.values()) else "mismatch",
        "checks": checks,
        "independent_metrics": actual,
        "sha256": _sha256(path),
    }


def fixed_trade_cost_overlay(
    base_net_pnl_usd: float,
    trades: int,
    product: str,
    additional_ticks_per_side: int,
) -> dict[str, Any]:
    mechanical_cost = (
        trades * 2 * additional_ticks_per_side * TICK_VALUE_USD[product]
    )
    return {
        "method": "fixed_trade_cost_overlay",
        "trade_identity_and_quantity_changed": False,
        "additional_ticks_per_side": additional_ticks_per_side,
        "mechanical_extra_cost_usd": mechanical_cost,
        "overlaid_net_pnl_usd": base_net_pnl_usd - mechanical_cost,
    }


def replay_topstep_mll(
    records: list[TradeRecord],
    starting_balance: float = TOPSTEP_STARTING_BALANCE,
    allowance: float = TOPSTEP_INITIAL_ALLOWANCE,
) -> dict[str, Any]:
    """Replay the end-of-day trailing MLL against native MAE and realized P&L."""

    balance = starting_balance
    floor = starting_balance - allowance
    first_breach: dict[str, Any] | None = None
    daily_path: list[dict[str, Any]] = []

    for index, trade in enumerate(records):
        balance_before = balance
        floor_before = floor
        worst_equity = balance_before + trade.adverse_excursion_usd
        realized_equity = balance_before + trade.pnl_usd
        if worst_equity <= floor_before and first_breach is None:
            realized_at_or_below = realized_equity <= floor_before
            first_breach = {
                "trade_number": trade.trade_number,
                "exact_timestamp_et": (
                    trade.exit_time.isoformat() if realized_at_or_below else None
                ),
                "bounded_after_entry_et": trade.entry_time.isoformat(),
                "bounded_no_later_than_exit_et": trade.exit_time.isoformat(),
                "timestamp_precision": (
                    "exit_timestamp_exact_for_realized_breach"
                    if realized_at_or_below
                    else "intratrade_interval_only_native_export_has_no_mae_timestamp"
                ),
                "active_floor_usd": round(floor_before, 2),
                "worst_equity_usd": round(worst_equity, 2),
            }

        balance = realized_equity
        next_date = records[index + 1].exit_time.date() if index + 1 < len(records) else None
        if next_date != trade.exit_time.date():
            floor = max(floor, min(starting_balance, balance - allowance))
            daily_path.append(
                {
                    "session_date": trade.exit_time.strftime("%Y-%m-%d"),
                    "end_of_day_balance_usd": round(balance, 2),
                    "next_session_floor_usd": round(floor, 2),
                }
            )

    return {
        "account_type": "Topstep 50K Trading Combine",
        "starting_balance_usd": starting_balance,
        "initial_mll_floor_usd": starting_balance - allowance,
        "ending_balance_usd": round(balance, 2),
        "ending_mll_floor_usd": round(floor, 2),
        "breached": first_breach is not None,
        "first_breach": first_breach,
        "trade_count": len(records),
        "daily_path": daily_path,
    }


def rescale_to_micro(
    records: list[TradeRecord], quantity: int = 1
) -> list[TradeRecord]:
    """Scale the realized mini price path to micros with TopstepX micro fees.

    The mini export contains $5 round-turn commission and MAE contains the
    $2.50 entry-side charge.  Those dollar charges are removed before applying
    the 1/10 multiplier and the current $1.22 micro round-turn cost.
    """

    if quantity < 1:
        raise ValueError("micro quantity must be positive")
    scaled: list[TradeRecord] = []
    for trade in records:
        gross_price_pnl = trade.pnl_usd + trade.commission_usd
        micro_net = gross_price_pnl * 0.1 * quantity - TOPSTEPX_MICRO_ROUND_TURN_COST * quantity
        price_mae = trade.adverse_excursion_usd + trade.commission_usd / 2.0
        micro_mae = (
            price_mae * 0.1 * quantity
            - TOPSTEPX_MICRO_ROUND_TURN_COST / 2.0 * quantity
        )
        scaled.append(
            TradeRecord(
                trade_number=trade.trade_number,
                entry_time=trade.entry_time,
                exit_time=trade.exit_time,
                pnl_usd=micro_net,
                adverse_excursion_usd=micro_mae,
                commission_usd=TOPSTEPX_MICRO_ROUND_TURN_COST * quantity,
            )
        )
    return scaled


def _key(row: dict[str, Any]) -> str:
    return (
        f"{row['product']}_{row['timeframe_minutes']}m_"
        f"{row['entry_family']}_{row['target_r']}R"
    )


def analyze() -> dict[str, Any]:
    manifest = json.loads(MATRIX_RESULTS.read_text(encoding="utf-8"))
    verification: dict[str, Any] = {}
    topstep: dict[str, Any] = {}
    enriched: list[dict[str, Any]] = []

    for row in manifest["results"]:
        item = dict(row)
        key = _key(row)
        if row["export"]:
            path = EXPORT_ROOT / row["export"]
            check = verify_result(row, path)
            verification[key] = check
            actual = check["independent_metrics"]
            item.update(
                active_months=actual["active_months"],
                positive_months=actual["positive_months"],
                net_to_drawdown=(
                    round(row["net_pnl_usd"] / row["max_drawdown_usd"], 6)
                    if row["max_drawdown_usd"]
                    else None
                ),
            )
            topstep[key] = replay_topstep_mll(load_trade_records(path))
        else:
            verification[key] = {
                "status": "verified_zero_trade_native_no_export",
                "checks": {"trades": row["trades"] == 0},
            }
            item.update(active_months=0, positive_months=0, net_to_drawdown=None)
        enriched.append(item)

    best_keys = {
        "ES": "ES_5m_breakout_retest_3R",
        "NQ": "NQ_5m_orb_fvg_3R",
        "RTY": "RTY_1m_confirmed_breakout_3R",
        "RTY_risk_adjusted_runner_up": "RTY_5m_breakout_retest_3R",
    }
    row_by_key = {_key(row): row for row in manifest["results"]}
    micro_replays: dict[str, Any] = {}
    for label, key in best_keys.items():
        row = row_by_key[key]
        records = load_trade_records(EXPORT_ROOT / row["export"])
        quantities: dict[str, Any] = {}
        for quantity in (1, 5, 10):
            scaled = rescale_to_micro(records, quantity)
            quantities[str(quantity)] = {
                "ledger_metrics": ledger_metrics(scaled),
                "topstep_mll": replay_topstep_mll(scaled),
                "maximum_realized_mae_usd": round(
                    max(abs(trade.adverse_excursion_usd) for trade in scaled), 2
                ),
            }
        passing_quantities = []
        for quantity in range(1, 51):
            scaled = rescale_to_micro(records, quantity)
            replay = replay_topstep_mll(scaled)
            max_mae = max(abs(trade.adverse_excursion_usd) for trade in scaled)
            if not replay["breached"] and max_mae <= 500.0:
                passing_quantities.append(quantity)
        micro_replays[label] = {
            "source_configuration": key,
            "micro_symbol": MICRO_SYMBOL[row["product"]],
            "evidence_role": "derived_from_native_mini_price_path_not_native_micro_backtest",
            "round_turn_cost_usd_per_micro": TOPSTEPX_MICRO_ROUND_TURN_COST,
            "quantities": quantities,
            "maximum_quantity_passing_mll_and_realized_mae_proxy_500_usd": (
                max(passing_quantities) if passing_quantities else None
            ),
        }

    overlays: dict[str, Any] = {}
    for key in ("RTY_1m_confirmed_breakout_3R", "RTY_5m_breakout_retest_3R"):
        row = row_by_key[key]
        overlays[key] = [
            fixed_trade_cost_overlay(row["net_pnl_usd"], row["trades"], "RTY", ticks)
            for ticks in (1, 2)
        ]

    all_verified = all(
        value["status"] in {"verified", "verified_zero_trade_native_no_export"}
        for value in verification.values()
    )
    stress_verification: dict[str, Any] = {}
    stress_trade_sets: dict[str, Any] = {}
    stress_topstep: dict[str, Any] = {}
    for row in manifest["stress_results"]:
        path = EXPORT_ROOT / row["export"]
        key = (
            f"{_key(row)}_plus{row['additional_ticks_per_side']}_ticks_per_side"
        )
        stress_verification[key] = verify_result(row, path)
        base_key = _key(row)
        base_records = load_trade_records(EXPORT_ROOT / row_by_key[base_key]["export"])
        stress_records = load_trade_records(path)
        stress_topstep[key] = replay_topstep_mll(stress_records)
        base_by_entry = {trade.entry_time.isoformat(): trade for trade in base_records}
        stress_by_entry = {trade.entry_time.isoformat(): trade for trade in stress_records}
        base_entries = set(base_by_entry)
        stress_entries = set(stress_by_entry)
        common_entries = base_entries & stress_entries
        removed_entries = base_entries - stress_entries
        removed_base_pnl = sum(base_by_entry[key].pnl_usd for key in removed_entries)
        mechanical_common_cost = (
            len(common_entries)
            * 2
            * row["additional_ticks_per_side"]
            * TICK_VALUE_USD[row["product"]]
        )
        base_net = sum(trade.pnl_usd for trade in base_records)
        stress_net = sum(trade.pnl_usd for trade in stress_records)
        counterfactual_before_path_effect = (
            base_net - removed_base_pnl - mechanical_common_cost
        )
        stress_trade_sets[key] = {
            "base_trade_count": len(base_records),
            "stress_trade_count": len(stress_records),
            "unchanged_entry_timestamp_count": len(common_entries),
            "removed_entry_timestamps_et": sorted(removed_entries),
            "added_entry_timestamps_et": sorted(stress_entries - base_entries),
            "removed_trades_base_pnl_usd": round(removed_base_pnl, 2),
            "mechanical_extra_cost_on_retained_trades_usd": round(
                mechanical_common_cost, 2
            ),
            "counterfactual_after_selection_and_mechanical_cost_usd": round(
                counterfactual_before_path_effect, 2
            ),
            "entry_exit_stop_target_path_effect_usd": round(
                stress_net - counterfactual_before_path_effect, 2
            ),
            "outcome_sign_changes": [
                {
                    "entry_timestamp_et": entry,
                    "base_pnl_usd": base_by_entry[entry].pnl_usd,
                    "stress_pnl_usd": stress_by_entry[entry].pnl_usd,
                }
                for entry in sorted(common_entries)
                if (base_by_entry[entry].pnl_usd > 0)
                != (stress_by_entry[entry].pnl_usd > 0)
            ],
        }
    stress_verified = all(
        value["status"] == "verified" for value in stress_verification.values()
    )
    return {
        "schema_version": "tradingview_orb15_completed_analysis_v1",
        "matrix_cells": len(manifest["results"]),
        "completed_cells": len(manifest["results"]),
        "native_trade_exports": sum(bool(row["export"]) for row in manifest["results"]),
        "independent_ledger_verification": {
            "status": "verified" if all_verified else "mismatch",
            "cells": verification,
        },
        "stress_ledger_verification": {
            "status": "verified" if stress_verified else "mismatch",
            "cells": stress_verification,
        },
        "leaderboard": sorted(
            enriched,
            key=lambda row: (row["net_pnl_usd"], row["trades"]),
            reverse=True,
        ),
        "fixed_trade_cost_overlays": overlays,
        "native_full_replay_stresses": manifest["stress_results"],
        "stress_trade_set_comparison": stress_trade_sets,
        "stress_topstep_mll_replays": stress_topstep,
        "topstep_mll_replays": topstep,
        "micro_contract_replays": micro_replays,
        "constraints": {
            "strategy_entry_cutoff_et": "11:00",
            "strategy_forced_flat_et": "15:55",
            "topstep_required_flat_ct": "15:10",
            "topstep_required_flat_et": "16:10",
            "broker_execution_enabled": False,
            "validation_and_holdout_accessed": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=REPORT_ROOT / "completed_analysis.json",
    )
    args = parser.parse_args()
    result = analyze()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "output": str(args.output),
        "matrix_cells": result["matrix_cells"],
        "verification": result["independent_ledger_verification"]["status"],
    }, sort_keys=True))


if __name__ == "__main__":
    main()
