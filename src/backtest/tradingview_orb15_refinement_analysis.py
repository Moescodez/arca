"""Independent checks for holiday-corrected ORB15 and native micro exports."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.backtest.tradingview_orb15_analysis import (
    TradeRecord,
    ledger_metrics,
    load_trade_records,
)
from src.backtest.tradingview_orb15_spec_v1_3 import CASH_CLOSED_SESSIONS


ROOT = Path(__file__).resolve().parents[2]
REPORT_ROOT = ROOT / "reports/futures/tradingview_orb15_refinement"
CORRECTED = REPORT_ROOT / "native_exports/corrected"
MICRO = REPORT_ROOT / "native_exports/micro"
INDICATOR = REPORT_ROOT / "native_exports/indicator"
STRESS = REPORT_ROOT / "native_exports/stress_corrected"
OLD_MATRIX = ROOT / "reports/futures/tradingview_orb15/native_exports/matrix"
TOPSTEP_START = 50_000.0
TOPSTEP_ALLOWANCE = 2_000.0
TOPSTEP_PROFIT_TARGET = 3_000.0
TOPSTEP_CONSISTENCY = 0.55


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def replay_topstep(records: list[TradeRecord]) -> dict[str, Any]:
    """Replay the 50K Combine EOD-trailing MLL on actual native trades.

    Native exports report trade-level adverse excursion but do not timestamp
    the MAE.  Consequently an unrealized breach is bounded to the entry/exit
    interval; a realized breach at exit has an exact timestamp.
    """

    records = sorted(records, key=lambda row: (row.exit_time, row.trade_number))
    balance = TOPSTEP_START
    floor = TOPSTEP_START - TOPSTEP_ALLOWANCE
    min_buffer = float("inf")
    first_breach: dict[str, Any] | None = None
    daily_pnl: dict[str, float] = {}
    path: list[dict[str, Any]] = []

    for index, trade in enumerate(records):
        balance_before = balance
        active_floor = floor
        worst_equity = balance_before + trade.adverse_excursion_usd
        realized_equity = balance_before + trade.pnl_usd
        buffer = worst_equity - active_floor
        min_buffer = min(min_buffer, buffer)
        session = trade.exit_time.strftime("%Y-%m-%d")
        daily_pnl[session] = daily_pnl.get(session, 0.0) + trade.pnl_usd

        if buffer <= 0 and first_breach is None:
            realized_breach = realized_equity <= active_floor
            first_breach = {
                "trade_number": trade.trade_number,
                "entry_time": trade.entry_time.isoformat(),
                "exit_time": trade.exit_time.isoformat(),
                "exact_timestamp": trade.exit_time.isoformat() if realized_breach else None,
                "timestamp_precision": (
                    "exact_exit_for_realized_breach"
                    if realized_breach
                    else "entry_exit_interval_native_export_has_no_mae_timestamp"
                ),
                "active_floor_usd": round(active_floor, 2),
                "worst_equity_usd": round(worst_equity, 2),
            }

        balance = realized_equity
        next_session = (
            records[index + 1].exit_time.strftime("%Y-%m-%d")
            if index + 1 < len(records)
            else None
        )
        if next_session != session:
            floor = max(floor, min(TOPSTEP_START, balance - TOPSTEP_ALLOWANCE))
            best_day = max([0.0, *daily_pnl.values()])
            adjusted_target = max(
                TOPSTEP_PROFIT_TARGET,
                best_day / TOPSTEP_CONSISTENCY if best_day else TOPSTEP_PROFIT_TARGET,
            )
            path.append({
                "session": session,
                "daily_pnl_usd": round(daily_pnl[session], 2),
                "end_balance_usd": round(balance, 2),
                "next_floor_usd": round(floor, 2),
                "adjusted_profit_target_usd": round(adjusted_target, 2),
            })

    total_profit = balance - TOPSTEP_START
    best_day = max([0.0, *daily_pnl.values()])
    adjusted_target = max(
        TOPSTEP_PROFIT_TARGET,
        best_day / TOPSTEP_CONSISTENCY if best_day else TOPSTEP_PROFIT_TARGET,
    )
    return {
        "starting_balance_usd": TOPSTEP_START,
        "initial_floor_usd": TOPSTEP_START - TOPSTEP_ALLOWANCE,
        "ending_balance_usd": round(balance, 2),
        "ending_floor_usd": round(floor, 2),
        "minimum_intratrade_buffer_usd": (
            round(min_buffer, 2) if records else None
        ),
        "breached": first_breach is not None,
        "first_breach": first_breach,
        "profit_target_usd": TOPSTEP_PROFIT_TARGET,
        "best_day_usd": round(best_day, 2),
        "adjusted_consistency_target_usd": round(adjusted_target, 2),
        "profit_target_met": total_profit >= TOPSTEP_PROFIT_TARGET,
        "consistency_met": total_profit > 0 and best_day / total_profit <= TOPSTEP_CONSISTENCY,
        "combine_passed_on_terminal_path": (
            first_breach is None and total_profit >= adjusted_target
        ),
        "daily_path": path,
    }


def realized_plus_mae_drawdown(records: list[TradeRecord]) -> float:
    """Independent lower-information DD from realized peaks and native MAE."""
    equity = TOPSTEP_START
    peak = equity
    maximum = 0.0
    for trade in sorted(records, key=lambda row: (row.exit_time, row.trade_number)):
        maximum = max(maximum, peak - (equity + trade.adverse_excursion_usd))
        equity += trade.pnl_usd
        peak = max(peak, equity)
    return round(maximum, 2)


def analyze_export(path: Path) -> dict[str, Any]:
    records = load_trade_records(path)
    metrics = ledger_metrics(records)
    holiday_trades = [
        trade.trade_number
        for trade in records
        if trade.entry_time.strftime("%Y-%m-%d") in CASH_CLOSED_SESSIONS
    ]
    return {
        "file": path.name,
        "sha256": sha256(path),
        "metrics": metrics,
        "independent_realized_plus_mae_drawdown_usd": realized_plus_mae_drawdown(records),
        "topstep_50k": replay_topstep(records),
        "cash_holiday_trade_numbers": holiday_trades,
    }


def analyze() -> dict[str, Any]:
    corrected: dict[str, Any] = {}
    for path in sorted(CORRECTED.glob("*.csv")):
        item = analyze_export(path)
        old_path = OLD_MATRIX / path.name
        if old_path.exists():
            old = ledger_metrics(load_trade_records(old_path))
            new = item["metrics"]
            item["prior_v1_2"] = old
            item["holiday_correction_delta"] = {
                "trades": new["trades"] - old["trades"],
                "net_pnl_usd": round(new["net_pnl_usd"] - old["net_pnl_usd"], 2),
            }
        corrected[path.stem] = item

    micro = {path.stem: analyze_export(path) for path in sorted(MICRO.glob("*.csv"))}
    stress = {path.stem: analyze_export(path) for path in sorted(STRESS.glob("*.csv"))}
    indicators = {
        path.stem: analyze_export(path) for path in sorted(INDICATOR.glob("*.csv"))
    }
    indicators["RTY_5m_breakout_retest_3R_q1_baseline"] = corrected[
        "RTY_5m_breakout_retest_3R"
    ]
    for suffix in ("base_slip1", "vwap_slip1", "ema_slip1"):
        micro_key = f"M2K_5m_breakout_retest_3R_q10_{suffix}"
        indicators[micro_key.replace("base_slip1", "baseline")] = micro[micro_key]
    for symbol, quantity in (("RTY", 1), ("M2K", 10)):
        key = f"{symbol}_5m_breakout_retest_3R_q{quantity}_rvol"
        indicators[key] = {
            "file": None,
            "sha256": None,
            "metrics": {
                "trades": 0,
                "winners": 0,
                "net_pnl_usd": 0.0,
                "profit_factor": None,
                "expectancy_usd": None,
            },
            "topstep_50k": replay_topstep([]),
            "native_zero_trade_report": True,
        }
    result = {
        "schema_version": "tradingview_orb15_refinement_analysis_v1",
        "evidence_scope": "development-only; validation and holdout sealed",
        "broker_execution_enabled": False,
        "holiday_policy": "cash-closed NYSE sessions are ineligible for a 09:30 ET cash-opening strategy",
        "corrected": corrected,
        "native_micro": micro,
        "indicator_confirmations": indicators,
        "holiday_corrected_mini_stress": stress,
        "all_corrected_exports_exclude_cash_holiday_trades": all(
            not row["cash_holiday_trade_numbers"] for row in corrected.values()
        ),
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    (REPORT_ROOT / "independent_analysis.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result


if __name__ == "__main__":
    result = analyze()
    print(json.dumps({
        "corrected_exports": len(result["corrected"]),
        "native_micro_exports": len(result["native_micro"]),
        "indicator_results": len(result["indicator_confirmations"]),
        "holiday_corrected_mini_stress_results": len(
            result["holiday_corrected_mini_stress"]
        ),
        "cash_holiday_check": result["all_corrected_exports_exclude_cash_holiday_trades"],
    }, indent=2))
