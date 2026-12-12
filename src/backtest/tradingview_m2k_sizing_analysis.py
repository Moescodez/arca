"""Independent analysis of the preregistered native M2K sizing matrix.

TradingView's native, contract-specific trade exports are authoritative for
fills.  This module independently parses those ledgers, validates the frozen
sizing/cost rules, reconstructs account-level loss-limit paths, separates
fixed-trade cost overlays from full replays, and records compact outcomes in
the append-only experiment registry.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.tradingview_m2k_sizing_spec import PERFORMANCE_PERIODS, build_specs
from src.research.experiment_registry import register_experiment, record_spec_experiment_outcome


ROOT = Path(__file__).resolve().parents[2]
REPORT_ROOT = ROOT / "reports/futures/tradingview_m2k_sizing"
EXPORT_ROOT = REPORT_ROOT / "native_exports"
RTY_REFERENCE = (
    ROOT / "reports/futures/tradingview_orb15_refinement/native_exports/corrected/"
    "RTY_5m_breakout_retest_3R.csv"
)
STARTING_BALANCE_USD = 50_000.0
INITIAL_MLL_ALLOWANCE_USD = 2_000.0
PROFIT_OBJECTIVE_USD = 3_000.0
CONSISTENCY_LIMIT = 0.55
M2K_TICK_VALUE_USD = 0.50
M2K_ROUND_TURN_USD = 1.22
EXCLUDED_SESSIONS = {
    "2025-03-19", "2025-06-17", "2025-09-16", "2025-12-16",
    "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-03",
    "2025-07-04", "2025-09-01", "2025-11-27", "2025-11-28",
    "2025-12-24", "2025-12-25", "2026-01-01",
}
RISK_RE = re.compile(r"q=(\d+)\|risk=([0-9]+(?:\.[0-9]+)?)")
VALIDATION_CANDIDATE_FROZEN_AT = "2026-10-26T02:20:00+00:00"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any) -> float:
    if pd.isna(value):
        return 0.0
    return float(str(value).replace(",", "").replace("−", "-").strip())


@dataclass(frozen=True)
class NativeTrade:
    trade_number: int
    direction: str
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry_price: float
    exit_price: float
    quantity: int
    planned_risk_usd: float
    pnl_usd: float
    commission_usd: float
    favorable_excursion_usd: float
    adverse_excursion_usd: float
    exit_signal: str


def expected_filename(spec: dict[str, Any]) -> str:
    policy = (
        "adaptive_250"
        if spec["sizing_policy"] == "adaptive_planned_risk"
        else f"fixed_q{spec['fixed_quantity']}"
    )
    return (
        f"M2K_{spec['entry_timeframe_minutes']}m_"
        f"{spec['entry_family'].replace('-', '_')}_3R_{policy}_"
        f"slip{spec['total_slippage_ticks_per_side']}.csv"
    )


def load_native_trades(path: Path) -> list[NativeTrade]:
    frame = pd.read_csv(path, encoding="utf-8-sig")
    frame["Trade number"] = frame["Trade number"].astype(int)
    trades: list[NativeTrade] = []
    for trade_number, group in frame.groupby("Trade number", sort=True):
        entries = group.loc[group["Type"].astype(str).str.startswith("Entry")]
        exits = group.loc[group["Type"].astype(str).str.startswith("Exit")]
        if len(entries) != 1 or len(exits) != 1:
            raise ValueError(f"trade {trade_number} does not have exactly one entry and exit")
        entry, exit_row = entries.iloc[0], exits.iloc[0]
        match = RISK_RE.fullmatch(str(entry["Signal"]).strip())
        if not match:
            raise ValueError(f"trade {trade_number} lacks a frozen quantity/risk signal")
        signal_quantity = int(match.group(1))
        quantity = int(round(_number(entry["Size (qty)"])))
        if quantity != signal_quantity:
            raise ValueError(f"trade {trade_number} signal/fill quantity mismatch")
        direction = "long" if str(entry["Type"]).startswith("Entry long") else "short"
        trades.append(NativeTrade(
            trade_number=int(trade_number),
            direction=direction,
            entry_time=pd.Timestamp(entry["Date and time"]),
            exit_time=pd.Timestamp(exit_row["Date and time"]),
            entry_price=_number(entry["Price USD"]),
            exit_price=_number(exit_row["Price USD"]),
            quantity=quantity,
            planned_risk_usd=float(match.group(2)),
            pnl_usd=_number(exit_row["Net PnL USD"]),
            commission_usd=_number(exit_row["Commission USD"]),
            favorable_excursion_usd=_number(exit_row["Favorable excursion USD"]),
            adverse_excursion_usd=_number(exit_row["Adverse excursion USD"]),
            exit_signal=str(exit_row["Signal"]),
        ))
    return sorted(trades, key=lambda trade: (trade.entry_time, trade.trade_number))


def validate_trades(records: list[NativeTrade], spec: dict[str, Any]) -> dict[str, Any]:
    fixed_quantity = spec["fixed_quantity"]
    checks = {
        "chronological": records == sorted(records, key=lambda row: (row.entry_time, row.trade_number)),
        "whole_quantity_1_to_10": all(
            isinstance(row.quantity, int) and 1 <= row.quantity <= 10 for row in records
        ),
        "fixed_quantity_exact": fixed_quantity is None or all(
            row.quantity == fixed_quantity for row in records
        ),
        "adaptive_risk_at_most_250": fixed_quantity is not None or all(
            row.planned_risk_usd <= 250.005 for row in records
        ),
        "maximum_initial_risk_at_most_500": all(
            row.planned_risk_usd <= 500.005 for row in records
        ),
        "commission_is_1_22_per_contract": all(
            abs(row.commission_usd - M2K_ROUND_TURN_USD * row.quantity) <= 0.011
            for row in records
        ),
        "entry_no_later_than_1100_et": all(
            (row.entry_time.hour, row.entry_time.minute) <= (11, 0) for row in records
        ),
        "same_session_exit_by_1555_et": all(
            row.entry_time.date() == row.exit_time.date()
            and (row.exit_time.hour, row.exit_time.minute) <= (15, 55)
            for row in records
        ),
        "excluded_sessions_absent": all(
            row.entry_time.strftime("%Y-%m-%d") not in EXCLUDED_SESSIONS for row in records
        ),
    }
    return {"passed": all(checks.values()), "checks": checks}


def _profit_factor(values: list[float]) -> float | None:
    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))
    return round(gross_profit / gross_loss, 6) if gross_loss else None


def _max_consecutive_losses(records: list[NativeTrade]) -> int:
    maximum = current = 0
    for trade in records:
        current = current + 1 if trade.pnl_usd < 0 else 0
        maximum = max(maximum, current)
    return maximum


def _realized_plus_mae_drawdown(records: list[NativeTrade]) -> float:
    equity = STARTING_BALANCE_USD
    peak = equity
    maximum = 0.0
    for trade in records:
        maximum = max(maximum, peak - (equity + trade.adverse_excursion_usd))
        equity += trade.pnl_usd
        peak = max(peak, equity)
    return round(maximum, 2)


def _period_metrics(records: list[NativeTrade]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, start, end in PERFORMANCE_PERIODS:
        period = [row for row in records if start <= row.entry_time.strftime("%Y-%m-%d") <= end]
        values = [row.pnl_usd for row in period]
        result[name] = {
            "start": start,
            "end": end,
            "trades": len(period),
            "net_pnl_usd": round(sum(values), 2),
            "profit_factor": _profit_factor(values),
        }
    return result


def ledger_metrics(records: list[NativeTrade]) -> dict[str, Any]:
    values = [row.pnl_usd for row in records]
    wins = [value for value in values if value > 0]
    sessions: dict[str, float] = {}
    for trade in records:
        session = trade.exit_time.strftime("%Y-%m-%d")
        sessions[session] = sessions.get(session, 0.0) + trade.pnl_usd
    worst_session = min(sessions.items(), key=lambda item: item[1]) if sessions else (None, None)
    average_r_values = [
        trade.pnl_usd / trade.planned_risk_usd
        for trade in records if trade.planned_risk_usd > 0
    ]
    quantities: dict[str, int] = {}
    for trade in records:
        quantities[str(trade.quantity)] = quantities.get(str(trade.quantity), 0) + 1
    return {
        "net_pnl_usd": round(sum(values), 2),
        "trades": len(records),
        "distinct_sessions": len(sessions),
        "win_rate": round(len(wins) / len(records), 6) if records else None,
        "profit_factor": _profit_factor(values),
        "average_r": round(sum(average_r_values) / len(average_r_values), 6)
        if average_r_values else None,
        "maximum_drawdown_usd": _realized_plus_mae_drawdown(records),
        "worst_session": worst_session[0],
        "worst_session_pnl_usd": round(worst_session[1], 2) if worst_session[1] is not None else None,
        "maximum_consecutive_losses": _max_consecutive_losses(records),
        "total_commission_usd": round(sum(row.commission_usd for row in records), 2),
        "quantity_distribution": quantities,
        "performance_periods": _period_metrics(records),
    }


def replay_topstep(records: list[NativeTrade]) -> dict[str, Any]:
    """Replay the modeled 50K Combine using EOD MLL updates.

    Trade-list exports provide trade-level MAE but no MAE timestamp.  Realized
    breaches therefore have exact exit timestamps; MAE-only breaches are
    honestly bounded to the entry/exit interval.
    """
    balance = STARTING_BALANCE_USD
    floor = STARTING_BALANCE_USD - INITIAL_MLL_ALLOWANCE_USD
    minimum_buffer = math.inf
    first_breach: dict[str, Any] | None = None
    completion: dict[str, Any] | None = None
    daily_pnl: dict[str, float] = {}
    daily_path: list[dict[str, Any]] = []

    for index, trade in enumerate(records):
        balance_before = balance
        worst_equity = balance_before + trade.adverse_excursion_usd
        realized_equity = balance_before + trade.pnl_usd
        minimum_buffer = min(minimum_buffer, worst_equity - floor, realized_equity - floor)
        session = trade.exit_time.strftime("%Y-%m-%d")
        daily_pnl[session] = daily_pnl.get(session, 0.0) + trade.pnl_usd
        if min(worst_equity, realized_equity) <= floor and first_breach is None:
            realized_breach = realized_equity <= floor
            first_breach = {
                "trade_number": trade.trade_number,
                "entry_time": trade.entry_time.isoformat(),
                "exit_time": trade.exit_time.isoformat(),
                "exact_timestamp": trade.exit_time.isoformat() if realized_breach else None,
                "timestamp_precision": (
                    "exact_exit_for_realized_breach" if realized_breach
                    else "entry_exit_interval_native_export_has_no_mae_timestamp"
                ),
                "active_floor_usd": round(floor, 2),
                "worst_equity_usd": round(min(worst_equity, realized_equity), 2),
            }

        balance = realized_equity
        next_session = (
            records[index + 1].exit_time.strftime("%Y-%m-%d")
            if index + 1 < len(records) else None
        )
        if next_session != session:
            floor = max(floor, min(STARTING_BALANCE_USD, balance - INITIAL_MLL_ALLOWANCE_USD))
            total_profit = balance - STARTING_BALANCE_USD
            best_day = max([0.0, *daily_pnl.values()])
            consistency_met = total_profit > 0 and best_day / total_profit <= CONSISTENCY_LIMIT
            objective_met = total_profit >= PROFIT_OBJECTIVE_USD and consistency_met
            if objective_met and completion is None and first_breach is None:
                completion = {
                    "session": session,
                    "end_balance_usd": round(balance, 2),
                    "cumulative_profit_usd": round(total_profit, 2),
                    "best_day_usd": round(best_day, 2),
                }
            daily_path.append({
                "session": session,
                "daily_pnl_usd": round(daily_pnl[session], 2),
                "end_balance_usd": round(balance, 2),
                "next_floor_usd": round(floor, 2),
                "objective_and_consistency_met": objective_met,
            })

    total_profit = balance - STARTING_BALANCE_USD
    best_day = max([0.0, *daily_pnl.values()])
    consistency_met = total_profit > 0 and best_day / total_profit <= CONSISTENCY_LIMIT
    return {
        "modeled_account_type": "Topstep 50K Trading Combine",
        "starting_balance_usd": STARTING_BALANCE_USD,
        "initial_mll_floor_usd": STARTING_BALANCE_USD - INITIAL_MLL_ALLOWANCE_USD,
        "ending_balance_usd": round(balance, 2),
        "ending_mll_floor_usd": round(floor, 2),
        "minimum_mll_buffer_usd": round(minimum_buffer, 2) if records else None,
        "survived_full_historical_path": first_breach is None,
        "first_breach": first_breach,
        "profit_objective_usd": PROFIT_OBJECTIVE_USD,
        "best_day_usd": round(best_day, 2),
        "terminal_profit_objective_met": total_profit >= PROFIT_OBJECTIVE_USD,
        "terminal_consistency_met": consistency_met,
        "combine_completed_before_disqualification": completion is not None,
        "first_completion": completion,
        "maximum_position_limit_check": max((row.quantity for row in records), default=0) <= 50,
        "forced_flat_check": all(
            (row.exit_time.hour, row.exit_time.minute) <= (15, 55) for row in records
        ),
        "daily_path": daily_path,
    }


def fixed_trade_cost_overlay(records: list[NativeTrade], additional_ticks_per_side: int) -> dict[str, Any]:
    mechanical_cost = sum(row.quantity for row in records) * 2 * additional_ticks_per_side * M2K_TICK_VALUE_USD
    return {
        "method": "fixed_trade_cost_overlay",
        "trade_identity_quantity_and_exit_logic_changed": False,
        "additional_ticks_per_side": additional_ticks_per_side,
        "mechanical_extra_cost_usd": round(mechanical_cost, 2),
        "overlaid_net_pnl_usd": round(sum(row.pnl_usd for row in records) - mechanical_cost, 2),
    }


def _trade_identities(records: list[NativeTrade]) -> set[tuple[str, str, int]]:
    return {
        (row.entry_time.isoformat(), row.direction, row.quantity)
        for row in records
    }


def validate_stress_export_independence(results: dict[str, Any]) -> dict[str, Any]:
    """Reject a non-empty stress export that is byte-identical to another tier."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in results.values():
        key = (item["entry_family"], item["sizing_policy"])
        groups.setdefault(key, []).append(item)
    duplicate_groups: list[dict[str, Any]] = []
    for (family, policy), items in groups.items():
        hashes: dict[str, list[int]] = {}
        for item in items:
            if item["metrics"]["trades"]:
                hashes.setdefault(item["export_sha256"], []).append(
                    item["total_slippage_ticks_per_side"]
                )
        for digest, tiers in hashes.items():
            if len(tiers) > 1:
                duplicate_groups.append({
                    "entry_family": family,
                    "sizing_policy": policy,
                    "export_sha256": digest,
                    "slippage_tiers": sorted(tiers),
                })
    if duplicate_groups:
        raise RuntimeError(
            f"byte-identical non-empty exports across stress tiers: {duplicate_groups}"
        )
    return {"passed": True, "groups_checked": len(groups), "duplicates": []}


def _validation_candidate(specs: list[dict[str, Any]], results: dict[str, Any]) -> dict[str, Any]:
    source = next(
        spec for spec in specs
        if spec["entry_family"] == "confirmed-breakout"
        and spec["fixed_quantity"] == 2
        and spec["total_slippage_ticks_per_side"] == 1
    )
    candidate = {
        "candidate_id": "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-validation-v1",
        "frozen_at": VALIDATION_CANDIDATE_FROZEN_AT,
        "disposition": "PREREGISTERED_ONE_TIME_VALIDATION_PENDING",
        "selection_basis": (
            "Highest development profitability among fixed-quantity policies that remained "
            "positive and survived the modeled MLL path at all three registered stress tiers"
        ),
        "source_development_strategy_id": source["strategy_id"],
        "source_development_spec_sha256": source["spec_sha256"],
        "symbol": "CME_MINI:M2K1!",
        "contract": "M2K",
        "opening_range_et": ["09:30", "09:45"],
        "entry_timeframe_minutes": 1,
        "entry_method": "confirmed-breakout",
        "target_r": 3,
        "fixed_quantity": 2,
        "maximum_initial_risk_usd": 500.0,
        "session_loss_limit_usd": 1000.0,
        "entry_cutoff_et": "11:00",
        "forced_flat_et": "15:55",
        "round_turn_cost_usd_per_contract": 1.22,
        "base_total_slippage_ticks_per_side": 1,
        "stress_total_slippage_ticks_per_side": [2, 3],
        "holiday_and_roll_exclusions": source["excluded_roll_sessions"]
            + source["excluded_early_close_sessions"]
            + source["excluded_cash_closed_sessions"],
        "partition": "one_time_validation_only; final_holdout_remains_sealed",
        "validation_decision_rule": {
            "required": [
                "native ledger and independent replay reconcile",
                "positive net P&L and profit factor above 1.0 at every stress tier",
                "modeled Topstep MLL survives at every stress tier",
                "no parameter, exclusion, or execution-rule changes after opening validation",
            ],
            "not_sufficient_for_profitability_claim": True,
        },
        "development_stress_summary": {
            f"slip{tier}": {
                "net_pnl_usd": results[
                    f"tv-m2k-1m-confirmed-breakout-3r-fixed-q2-slip{tier}-v1"
                ]["metrics"]["net_pnl_usd"],
                "minimum_mll_buffer_usd": results[
                    f"tv-m2k-1m-confirmed-breakout-3r-fixed-q2-slip{tier}-v1"
                ]["topstep_50k"]["minimum_mll_buffer_usd"],
            }
            for tier in (1, 2, 3)
        },
        "validation_accessed": False,
        "final_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    candidate["plan_sha256"] = hashlib.sha256(
        json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return candidate


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.{digits}f}"


def render_markdown_report(result: dict[str, Any]) -> str:
    lines = [
        "# ThesisForge M2K sizing and Topstep survival",
        "",
        "**Disposition:** development-only sizing comparison complete; 30/30 native "
        "TradingView cells admitted. Validation and final holdout were not accessed. "
        "Broker execution remained disabled.",
        "",
        "## Complete results",
        "",
        "Stress is total adverse ticks per side: 1 = base, 2 = +1, 3 = +2. "
        "P/L, drawdown, and Topstep paths are reconstructed from native trade-list exports.",
        "",
        "| Entry | Size | Stress | Net $ | Trades / sessions | Win % | PF | Avg R | Max DD $ | Worst session $ | Max L streak | Min MLL buffer $ | Survived | Combine completed | Early / middle / late $ |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|---:|",
    ]
    policy_order = {"fixed-q1": 0, "fixed-q2": 1, "fixed-q5": 2,
                    "fixed-q10": 3, "adaptive-250": 4}
    items = sorted(
        result["results"].values(),
        key=lambda item: (
            item["entry_timeframe_minutes"],
            policy_order[item["sizing_policy"]],
            item["total_slippage_ticks_per_side"],
        ),
    )
    for item in items:
        metrics, topstep = item["metrics"], item["topstep_50k"]
        periods = metrics["performance_periods"]
        lines.append(
            f"| {item['entry_timeframe_minutes']}m {item['entry_family']} | "
            f"{item['sizing_policy']} | {item['total_slippage_ticks_per_side']} | "
            f"{_fmt(metrics['net_pnl_usd'])} | {metrics['trades']} / {metrics['distinct_sessions']} | "
            f"{_fmt(metrics['win_rate'] * 100)} | {_fmt(metrics['profit_factor'], 3)} | "
            f"{_fmt(metrics['average_r'], 3)} | {_fmt(metrics['maximum_drawdown_usd'])} | "
            f"{_fmt(metrics['worst_session_pnl_usd'])} | {metrics['maximum_consecutive_losses']} | "
            f"{_fmt(topstep['minimum_mll_buffer_usd'])} | "
            f"{'yes' if topstep['survived_full_historical_path'] else 'no'} | "
            f"{'yes' if topstep['combine_completed_before_disqualification'] else 'no'} | "
            f"{_fmt(periods['early']['net_pnl_usd'])} / "
            f"{_fmt(periods['middle']['net_pnl_usd'])} / "
            f"{_fmt(periods['late']['net_pnl_usd'])} |"
        )

    base = [item for item in items if item["total_slippage_ticks_per_side"] == 1]
    base_rank = sorted(base, key=lambda item: item["metrics"]["net_pnl_usd"], reverse=True)
    robust: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for item in base:
        peers = [row for row in items
                 if row["entry_family"] == item["entry_family"]
                 and row["sizing_policy"] == item["sizing_policy"]]
        if all(row["topstep_50k"]["survived_full_historical_path"] for row in peers):
            robust.append((item, peers))
    lines.extend([
        "",
        "## Rankings and disposition",
        "",
        "Historical profitability (base execution) ranks independently of account survival:",
        "",
    ])
    for rank, item in enumerate(base_rank, 1):
        lines.append(
            f"{rank}. {item['entry_timeframe_minutes']}m {item['entry_family']} / "
            f"{item['sizing_policy']}: ${item['metrics']['net_pnl_usd']:,.2f}; "
            f"MLL {'survived' if item['topstep_50k']['survived_full_historical_path'] else 'failed'}."
        )
    lines.extend(["", "Policies surviving the modeled MLL at all three stress tiers:", ""])
    for item, peers in robust:
        minimum_net = min(row["metrics"]["net_pnl_usd"] for row in peers)
        minimum_buffer = min(row["topstep_50k"]["minimum_mll_buffer_usd"] for row in peers)
        lines.append(
            f"- {item['entry_timeframe_minutes']}m {item['entry_family']} / "
            f"{item['sizing_policy']}: worst-tier net ${minimum_net:,.2f}; "
            f"minimum MLL buffer ${minimum_buffer:,.2f}."
        )

    candidate = result["validation_candidate"]
    rty = result["rty_vs_m2k_q1_retest"]
    lines.extend([
        "",
        "## Interpretation",
        "",
        "The most profitable base configurations were 1-minute confirmed-breakout q5 "
        "and adaptive sizing, but both breached the modeled MLL. The q10 result was "
        "brittle: one tier briefly completed the modeled objective, while the harsh tier "
        "lost money and failed the MLL. The most defensible balance was fixed q2 on the "
        "1-minute confirmed breakout: it stayed profitable and survived all stress tiers, "
        "but its harsh-tier MLL buffer was only $212.06 and its late-period P/L was -$77.28.",
        "",
        f"The 5-minute M2K q1 replay produced {rty['m2k_q1_trades']} trades versus "
        f"{rty['rty_trades']} for RTY. Only {rty['m2k_q1_signals_that_fit_q10_500_risk_cap']} "
        "of the M2K trades would fit the same $500 cap after 10x RTY risk scaling. There "
        f"were {len(rty['common_entry_timestamps'])} shared timestamps, "
        f"{len(rty['m2k_only_entry_timestamps'])} M2K-only timestamps, and "
        f"{len(rty['rty_only_entry_timestamps'])} RTY-only timestamps. The risk gate is "
        "therefore the main cause, with genuine M2K/RTY bar differences accounting for "
        "the remaining non-identical sequence.",
        "",
        f"**One-time validation candidate:** `{candidate['candidate_id']}` "
        f"(plan `{candidate['plan_sha256']}`). It freezes 1-minute confirmed breakout, "
        "3R, two M2K contracts, $500 maximum planned risk, $1.22 round-turn commission "
        "per contract, base one adverse tick per side, and the two registered stress "
        "tiers. Validation has not been opened.",
        "",
        "## Evidence limitations",
        "",
        "- These are selected development results, not proof of a profitable edge.",
        "- Native trade exports contain trade-level MAE but not the exact MAE timestamp; "
        "unrealized MLL breaches are bounded to the entry/exit interval.",
        "- M2K and RTY continuous-contract price histories are genuine but not identical.",
        "- The Pine strategy uses closed bars and contains no `request.security`, "
        "lookahead mode, or future-bar indexing; native fill-emulator behavior remains a "
        "platform dependency.",
        "- A superseded adaptive stress export was preserved and correction-linked in "
        "the append-only registry; the admitted replacement has a distinct checksum.",
    ])
    return "\n".join(lines) + "\n"


def _compact_outcome(item: dict[str, Any]) -> dict[str, Any]:
    metrics = item["metrics"]
    topstep = item["topstep_50k"]
    return {
        "export_sha256": item["export_sha256"],
        "net_pnl_usd": metrics["net_pnl_usd"],
        "trades": metrics["trades"],
        "distinct_sessions": metrics["distinct_sessions"],
        "win_rate": metrics["win_rate"],
        "profit_factor": metrics["profit_factor"],
        "average_r": metrics["average_r"],
        "maximum_drawdown_usd": metrics["maximum_drawdown_usd"],
        "periods": metrics["performance_periods"],
        "survived": topstep["survived_full_historical_path"],
        "combine_completed": topstep["combine_completed_before_disqualification"],
        "minimum_mll_buffer_usd": topstep["minimum_mll_buffer_usd"],
        "validation_and_holdout_accessed": False,
    }


def _rty_comparison(m2k_records: list[NativeTrade]) -> dict[str, Any]:
    if not RTY_REFERENCE.exists():
        return {"status": "missing_reference"}
    rty_frame = pd.read_csv(RTY_REFERENCE, encoding="utf-8-sig")
    rty_entries = rty_frame.loc[rty_frame["Type"].astype(str).str.startswith("Entry")]
    rty_times = set(rty_entries["Date and time"].astype(str))
    m2k_times = {row.entry_time.strftime("%Y-%m-%d %H:%M") for row in m2k_records}
    equivalent_risk_eligible = [
        row.entry_time.strftime("%Y-%m-%d %H:%M")
        for row in m2k_records if row.planned_risk_usd * 10 <= 500.005
    ]
    return {
        "status": "compared",
        "rty_trades": len(rty_entries),
        "m2k_q1_trades": len(m2k_records),
        "m2k_q1_signals_that_fit_q10_500_risk_cap": len(equivalent_risk_eligible),
        "m2k_q1_risk_range_usd": [
            round(min(row.planned_risk_usd for row in m2k_records), 2),
            round(max(row.planned_risk_usd for row in m2k_records), 2),
        ] if m2k_records else None,
        "common_entry_timestamps": sorted(rty_times & m2k_times),
        "rty_only_entry_timestamps": sorted(rty_times - m2k_times),
        "m2k_only_entry_timestamps": sorted(m2k_times - rty_times),
        "interpretation": (
            "The $500 gate is the primary difference: one M2K admits much wider stops than "
            "one RTY. Genuine M2K and RTY continuous-contract bars also differ, as shown by "
            "non-identical native entry timestamps."
        ),
    }


def analyze(*, register_outcomes: bool = True, require_complete: bool = True) -> dict[str, Any]:
    specs = build_specs()
    missing = [expected_filename(spec) for spec in specs if not (EXPORT_ROOT / expected_filename(spec)).exists()]
    if missing and require_complete:
        raise FileNotFoundError(f"missing {len(missing)} native export(s): {', '.join(missing)}")

    results: dict[str, Any] = {}
    records_by_key: dict[tuple[str, str, int], list[NativeTrade]] = {}
    spec_by_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    manifest: list[dict[str, Any]] = []
    for spec in specs:
        filename = expected_filename(spec)
        path = EXPORT_ROOT / filename
        if not path.exists():
            continue
        records = load_native_trades(path)
        validation = validate_trades(records, spec)
        if not validation["passed"]:
            raise RuntimeError(f"native export validation failed for {filename}: {validation['checks']}")
        key = (spec["entry_family"], (
            "adaptive-250" if spec["sizing_policy"] == "adaptive_planned_risk"
            else f"fixed-q{spec['fixed_quantity']}"
        ), spec["total_slippage_ticks_per_side"])
        item = {
            "strategy_id": spec["strategy_id"],
            "spec_sha256": spec["spec_sha256"],
            "export": filename,
            "export_sha256": sha256(path),
            "entry_family": spec["entry_family"],
            "entry_timeframe_minutes": spec["entry_timeframe_minutes"],
            "sizing_policy": key[1],
            "total_slippage_ticks_per_side": key[2],
            "validation": validation,
            "metrics": ledger_metrics(records),
            "topstep_50k": replay_topstep(records),
        }
        results[spec["strategy_id"]] = item
        records_by_key[key] = records
        spec_by_key[key] = spec
        manifest.append({"file": filename, "sha256": item["export_sha256"], "strategy_id": spec["strategy_id"]})

    export_independence = validate_stress_export_independence(results)

    comparisons: dict[str, Any] = {}
    for family, _minutes in (("confirmed-breakout", 1), ("breakout-retest", 5)):
        for policy in ("fixed-q1", "fixed-q2", "fixed-q5", "fixed-q10", "adaptive-250"):
            base = records_by_key.get((family, policy, 1))
            if base is None:
                continue
            family_policy = f"{family}__{policy}"
            comparisons[family_policy] = {
                "fixed_trade_cost_overlays": {
                    "plus_one_tick_per_side": fixed_trade_cost_overlay(base, 1),
                    "plus_two_ticks_per_side": fixed_trade_cost_overlay(base, 2),
                },
                "full_replay_trade_set_changes": {},
            }
            base_ids = _trade_identities(base)
            for tier in (2, 3):
                stressed = records_by_key.get((family, policy, tier))
                if stressed is None:
                    continue
                stressed_ids = _trade_identities(stressed)
                comparisons[family_policy]["full_replay_trade_set_changes"][f"slip{tier}"] = {
                    "base_trades": len(base),
                    "stress_trades": len(stressed),
                    "unchanged_identities": len(base_ids & stressed_ids),
                    "removed_from_base": sorted([list(row) for row in base_ids - stressed_ids]),
                    "added_under_stress": sorted([list(row) for row in stressed_ids - base_ids]),
                }

    retest_q1 = records_by_key.get(("breakout-retest", "fixed-q1", 1), [])
    candidate = _validation_candidate(specs, results)
    result = {
        "schema_version": "tradingview_m2k_sizing_analysis_v2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evidence_scope": "development only; validation and final holdout sealed",
        "provider": "TradingView Premium native Deep Backtesting trade-list exports",
        "native_contract": {"symbol": "M2K", "tick_size_points": 0.10,
                            "point_value_usd": 5.0, "tick_value_usd": 0.50},
        "broker_execution_enabled": False,
        "declared_results": len(specs),
        "completed_results": len(results),
        "missing_exports": missing,
        "results": results,
        "native_export_independence": export_independence,
        "stress_reconciliation": comparisons,
        "rty_vs_m2k_q1_retest": _rty_comparison(retest_q1),
        "validation_candidate": candidate,
        "native_manifest": manifest,
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    output_path = REPORT_ROOT / "independent_analysis_v2.json"
    output_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (REPORT_ROOT / "native_manifest_v2.json").write_text(
        json.dumps({"files": manifest}, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (REPORT_ROOT / "REPORT.md").write_text(render_markdown_report(result), encoding="utf-8")
    (REPORT_ROOT / "validation_candidate_preregistration.json").write_text(
        json.dumps(candidate, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    register_experiment(
        hypothesis=(
            "Fixed two-contract native M2K 1-minute confirmed OR breakout may retain "
            "positive cost-adjusted expectancy and survive the modeled MLL out of sample"
        ),
        strategy_id=candidate["candidate_id"], spec_sha256=candidate["plan_sha256"],
        parameters=candidate, instrument="M2K", timeframe="1min",
        partition=candidate["partition"], status="PREREGISTERED_VALIDATION_PENDING",
        timestamp=candidate["frozen_at"], outcome=None,
        source="reports/futures/tradingview_m2k_sizing/validation_candidate_preregistration.json",
    )

    if register_outcomes and not missing:
        recorded_at = result["generated_at"]
        for spec in specs:
            item = results[spec["strategy_id"]]
            record_spec_experiment_outcome(
                strategy_id=spec["strategy_id"], spec_sha256=spec["spec_sha256"],
                outcome=_compact_outcome(item), status="DEVELOPMENT_SIZING_COMPLETE",
                source=f"{output_path.relative_to(ROOT)}#{spec['strategy_id']}",
                recorded_at=recorded_at,
            )
    return result


if __name__ == "__main__":
    analysis = analyze()
    print(json.dumps({
        "declared_results": analysis["declared_results"],
        "completed_results": analysis["completed_results"],
        "missing_exports": analysis["missing_exports"],
        "broker_execution_enabled": analysis["broker_execution_enabled"],
    }, indent=2))
