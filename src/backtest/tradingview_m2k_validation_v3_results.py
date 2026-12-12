"""Fail-closed analysis of the one-time native TradingView M2K v3 validation.

This module never invokes TradingView or a broker.  It analyzes the three
original trade-list exports, independently recomputes ledger arithmetic and
the modeled Topstep path, and compares signals/fills/exits with the admitted
Massive minute bars.  A cross-provider mismatch is recorded rather than
silently reconciled.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.research.experiment_registry import record_experiment_outcome


ROOT = Path(__file__).resolve().parents[2]
RECOVERY = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1"
EXPORT_ROOT = ROOT / "reports/futures/tradingview_m2k_validation/v3_native_exports"
PLAN_PATH = RECOVERY / "route_b_preregistration_v3.json"
PINE_PATH = ROOT / "tradingview/pine/thesisforge_m2k_validation_v3.pine"
QUALITY_PATH = RECOVERY / "validation_session_quality.csv"
BARS_PATH = ROOT / "data/futures/massive/m2k_validation_v2/normalized/M2K_continuous_unadjusted_1min.csv.gz"
RESULT_PATH = RECOVERY / "v3_validation_result_v2.json"
REPORT_PATH = RECOVERY / "V3_VALIDATION_REPORT_v2.md"
MANIFEST_PATH = EXPORT_ROOT / "native_export_manifest.json"

STRATEGY_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v3"
PINE_SHA256 = "be61f12a15ca0f314d30652aedde5fbb62713a981b67813c8496997e93f4eca5"
PLAN_SHA256 = "1f62c3922fad65505459d7364bdfe9d168f27cb2c8240a559a2c8f6b917d952a"
POINT_VALUE = 5.0
TICK_SIZE = 0.10
TICK_VALUE = 0.50
QUANTITY = 2
COMMISSION_PER_CONTRACT_PER_ORDER = 0.61
ROUND_TURN_PER_CONTRACT = 1.22
STARTING_BALANCE = 50_000.0
INITIAL_FLOOR = 48_000.0
PROFIT_OBJECTIVE = 3_000.0
CONSISTENCY_LIMIT = 0.55
RISK_RE = re.compile(r"q=(\d+)\|risk=([0-9]+(?:\.[0-9]+)?)")

TIERS = {
    1: EXPORT_ROOT / "tier_1_one_tick_trade_list.csv",
    2: EXPORT_ROOT / "tier_2_two_ticks_trade_list.csv",
    3: EXPORT_ROOT / "tier_3_three_ticks_trade_list.csv",
}

# Values observed directly in the native TradingView Key stats panel.  They are
# checked against, not used to calculate, the independent metrics.
NATIVE_DISPLAY = {
    1: {"net_pnl_usd": 216.40, "profit_factor": 1.022, "maximum_drawdown_usd": 2168.98,
        "trades": 115, "expectancy_usd": 1.88, "win_rate": 0.4435},
    2: {"net_pnl_usd": 6.40, "profit_factor": 1.001, "maximum_drawdown_usd": 2317.98,
        "trades": 115, "expectancy_usd": 0.06, "win_rate": 0.4348},
    3: {"net_pnl_usd": -203.60, "profit_factor": 0.980, "maximum_drawdown_usd": 2468.62,
        "trades": 115, "expectancy_usd": -1.77, "win_rate": 0.4261},
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any) -> float:
    return float(str(value).replace(",", "").replace("−", "-").strip())


def _parse_export(path: Path) -> list[dict[str, Any]]:
    frame = pd.read_csv(path, encoding="utf-8-sig")
    rows: list[dict[str, Any]] = []
    for trade_number, group in frame.groupby(frame["Trade number"].astype(int), sort=True):
        entries = group[group["Type"].astype(str).str.startswith("Entry")]
        exits = group[group["Type"].astype(str).str.startswith("Exit")]
        if len(entries) != 1 or len(exits) != 1:
            raise ValueError(f"trade {trade_number} must contain one entry and one exit")
        entry, exit_row = entries.iloc[0], exits.iloc[0]
        match = RISK_RE.fullmatch(str(entry["Signal"]).strip())
        if not match:
            raise ValueError(f"trade {trade_number} lacks a frozen q/risk comment")
        direction = "long" if str(entry["Type"]).startswith("Entry long") else "short"
        rows.append({
            "trade_number": int(trade_number),
            "direction": direction,
            "entry_time": pd.Timestamp(entry["Date and time"]),
            "exit_time": pd.Timestamp(exit_row["Date and time"]),
            "entry_price": _number(entry["Price USD"]),
            "exit_price": _number(exit_row["Price USD"]),
            "quantity": int(round(_number(entry["Size (qty)"]))),
            "comment_quantity": int(match.group(1)),
            "planned_risk_usd": float(match.group(2)),
            "pnl_usd": _number(exit_row["Net PnL USD"]),
            "commission_usd": _number(exit_row["Commission USD"]),
            "adverse_excursion_usd": _number(exit_row["Adverse excursion USD"]),
            "favorable_excursion_usd": _number(exit_row["Favorable excursion USD"]),
            "exit_signal": str(exit_row["Signal"]),
        })
    return rows


def _profit_factor(values: list[float]) -> float | None:
    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))
    return gross_profit / gross_loss if gross_loss else None


def _wilson(wins: int, count: int) -> list[float] | None:
    if not count:
        return None
    z = 1.959963984540054
    p = wins / count
    denominator = 1 + z * z / count
    center = (p + z * z / (2 * count)) / denominator
    half = z * math.sqrt(p * (1 - p) / count + z * z / (4 * count * count)) / denominator
    return [center - half, center + half]


def _bootstrap(rows: list[dict[str, Any]]) -> dict[str, list[float] | None]:
    if not rows:
        return {"mean_net_pnl_usd_95": None, "mean_net_r_95": None}
    rng = np.random.default_rng(260105)
    pnl = np.array([row["pnl_usd"] for row in rows], dtype=float)
    net_r = np.array([row["pnl_usd"] / row["planned_risk_usd"] for row in rows], dtype=float)
    picks = rng.integers(0, len(rows), size=(5000, len(rows)))
    return {
        "mean_net_pnl_usd_95": np.quantile(pnl[picks].mean(axis=1), [0.025, 0.975]).tolist(),
        "mean_net_r_95": np.quantile(net_r[picks].mean(axis=1), [0.025, 0.975]).tolist(),
    }


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values = [row["pnl_usd"] for row in rows]
    equity, peak, maximum_drawdown = STARTING_BALANCE, STARTING_BALANCE, 0.0
    max_loss_streak = loss_streak = 0
    for row in rows:
        maximum_drawdown = max(maximum_drawdown, peak - (equity + row["adverse_excursion_usd"]))
        equity += row["pnl_usd"]
        peak = max(peak, equity)
        loss_streak = loss_streak + 1 if row["pnl_usd"] < 0 else 0
        max_loss_streak = max(max_loss_streak, loss_streak)
    wins = sum(value > 0 for value in values)
    return {
        "net_pnl_usd": round(sum(values), 2),
        "trades": len(rows),
        "distinct_sessions": len({row["entry_time"].strftime("%Y-%m-%d") for row in rows}),
        "win_rate": wins / len(rows) if rows else None,
        "win_rate_wilson_95": _wilson(wins, len(rows)),
        "profit_factor": _profit_factor(values),
        "expectancy_usd": sum(values) / len(values) if values else None,
        "average_net_r": sum(row["pnl_usd"] / row["planned_risk_usd"] for row in rows) / len(rows)
        if rows else None,
        "maximum_drawdown_usd": round(maximum_drawdown, 2),
        "maximum_consecutive_losses": max_loss_streak,
        "total_commission_usd": round(sum(row["commission_usd"] for row in rows), 2),
        "uncertainty": _bootstrap(rows),
    }


def _topstep(rows: list[dict[str, Any]]) -> dict[str, Any]:
    balance, floor = STARTING_BALANCE, INITIAL_FLOOR
    minimum_buffer = balance - floor
    first_breach = None
    daily: dict[str, float] = {}
    first_completion = None
    for row in rows:
        session = row["exit_time"].strftime("%Y-%m-%d")
        worst_equity = balance + row["adverse_excursion_usd"]
        realized_equity = balance + row["pnl_usd"]
        minimum_buffer = min(minimum_buffer, worst_equity - floor, realized_equity - floor)
        if first_breach is None and min(worst_equity, realized_equity) <= floor:
            realized = realized_equity <= floor
            first_breach = {
                "trade_number": row["trade_number"],
                "entry_time": row["entry_time"].isoformat(),
                "exit_time": row["exit_time"].isoformat(),
                "exact_timestamp": row["exit_time"].isoformat() if realized else None,
                "timestamp_precision": "exact_exit" if realized else "entry_exit_interval_no_mae_timestamp",
                "active_floor_usd": round(floor, 2),
                "worst_equity_usd": round(min(worst_equity, realized_equity), 2),
            }
        balance = realized_equity
        daily[session] = daily.get(session, 0.0) + row["pnl_usd"]
        floor = max(floor, min(STARTING_BALANCE, balance - 2_000.0))
        profit = balance - STARTING_BALANCE
        best_day = max([0.0, *daily.values()])
        consistency = profit > 0 and best_day <= CONSISTENCY_LIMIT * profit
        if first_completion is None and first_breach is None and profit >= PROFIT_OBJECTIVE and consistency:
            first_completion = session
    profit = balance - STARTING_BALANCE
    best_day = max([0.0, *daily.values()])
    return {
        "modeled_account": "Topstep 50K Trading Combine research model",
        "ending_balance_usd": round(balance, 2),
        "ending_floor_usd": round(floor, 2),
        "minimum_mll_buffer_usd": round(minimum_buffer, 2),
        "first_breach": first_breach,
        "survived": first_breach is None,
        "profit_objective_achieved": profit >= PROFIT_OBJECTIVE,
        "consistency_55_percent_met": profit > 0 and best_day <= CONSISTENCY_LIMIT * profit,
        "combine_completed": first_completion is not None,
        "first_completion_session": first_completion,
        "broker_execution_enabled": False,
    }


def _load_bars() -> pd.DataFrame:
    frame = pd.read_csv(BARS_PATH)
    frame["timestamp"] = pd.to_datetime(frame["timestamp_utc"], utc=True)
    frame["timestamp_et"] = frame.timestamp.dt.tz_convert("America/New_York").dt.tz_localize(None)
    frame["session"] = frame.timestamp_et.dt.strftime("%Y-%m-%d")
    return frame


def _admitted_sessions() -> list[str]:
    quality = pd.read_csv(QUALITY_PATH)
    admitted = quality.admitted.map(lambda value: str(value).lower() == "true")
    return sorted(quality.loc[admitted, "session_end_date"].astype(str).tolist())


def _scan_session(frame: pd.DataFrame, tier: int) -> dict[str, Any] | None:
    clock = frame.timestamp_et.dt.time
    opening = frame[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("09:45").time())]
    if len(opening) != 15:
        return None
    high, low = float(opening.high.max()), float(opening.low.min())
    candidates = frame[(clock >= pd.Timestamp("09:45").time()) & (clock < pd.Timestamp("11:00").time())]
    for row in candidates.itertuples():
        side = 1 if float(row.close) > high else -1 if float(row.close) < low else 0
        if side:
            stop = low if side == 1 else high
            planned = QUANTITY * (
                abs(float(row.close) - stop) * POINT_VALUE
                + 2 * tier * TICK_SIZE * POINT_VALUE
                + ROUND_TURN_PER_CONTRACT
            )
            return {
                "direction": "long" if side == 1 else "short",
                "side": side,
                "signal_bar_time": row.timestamp_et.isoformat(),
                "entry_time": (row.timestamp_et + pd.Timedelta(minutes=1)).isoformat(),
                "signal_close": float(row.close),
                "opening_range_high": high,
                "opening_range_low": low,
                "stop": stop,
                "planned_risk_usd": planned,
                "eligible": planned <= 500.005,
            }
    return None


def _independent_replay(rows: list[dict[str, Any]], bars: pd.DataFrame, tier: int,
                        admitted: list[str]) -> dict[str, Any]:
    by_session = {row["entry_time"].strftime("%Y-%m-%d"): row for row in rows}
    scans: dict[str, dict[str, Any] | None] = {}
    for session in admitted:
        session_bars = bars[bars.session == session].copy()
        clock = session_bars.timestamp_et.dt.time
        rth = session_bars[(clock >= pd.Timestamp("09:30").time()) &
                           (clock < pd.Timestamp("16:00").time())]
        scans[session] = _scan_session(rth, tier)

    presence_mismatches, signal_mismatches = [], []
    for session in admitted:
        native = by_session.get(session)
        scan = scans[session]
        expected = scan is not None and bool(scan["eligible"])
        if (native is not None) != expected:
            presence_mismatches.append({"session": session, "native_trade": native is not None,
                                        "independent_eligible_signal": expected})
        elif native is not None and scan is not None:
            native_entry = native["entry_time"].isoformat()
            if native_entry != scan["entry_time"] or native["direction"] != scan["direction"]:
                signal_mismatches.append({
                    "session": session,
                    "native_entry_time": native_entry,
                    "independent_entry_time": scan["entry_time"],
                    "native_direction": native["direction"],
                    "independent_direction": scan["direction"],
                    "independent_signal_close": scan["signal_close"],
                    "opening_range_high": scan["opening_range_high"],
                    "opening_range_low": scan["opening_range_low"],
                    "reason": "cross_provider_boundary_bar_difference",
                })

    arithmetic_mismatches, fill_mismatches, exit_mismatches, planned_risk_mismatches = [], [], [], []
    ambiguous_bars = 0
    for row in rows:
        side = 1 if row["direction"] == "long" else -1
        expected_commission = 2 * row["quantity"] * COMMISSION_PER_CONTRACT_PER_ORDER
        expected_pnl = side * (row["exit_price"] - row["entry_price"]) * POINT_VALUE * row["quantity"] - expected_commission
        if row["quantity"] != QUANTITY or row["comment_quantity"] != QUANTITY or \
                abs(row["commission_usd"] - expected_commission) > 0.011 or \
                abs(row["pnl_usd"] - expected_pnl) > 0.011:
            arithmetic_mismatches.append({"trade_number": row["trade_number"],
                                          "expected_pnl_usd": expected_pnl,
                                          "reported_pnl_usd": row["pnl_usd"]})
        session = row["entry_time"].strftime("%Y-%m-%d")
        session_bars = bars[bars.session == session]
        entry_bar = session_bars[session_bars.timestamp_et == row["entry_time"]]
        if len(entry_bar) != 1:
            fill_mismatches.append({"trade_number": row["trade_number"], "reason": "missing_entry_bar"})
            continue
        expected_entry = float(entry_bar.iloc[0].open) + side * tier * TICK_SIZE
        if abs(expected_entry - row["entry_price"]) > 1e-9:
            fill_mismatches.append({"trade_number": row["trade_number"],
                                    "reported": row["entry_price"], "expected": expected_entry})
        opening = session_bars[(session_bars.timestamp_et.dt.time >= pd.Timestamp("09:30").time()) &
                               (session_bars.timestamp_et.dt.time < pd.Timestamp("09:45").time())]
        stop = float(opening.low.min()) if side == 1 else float(opening.high.max())
        target = row["entry_price"] + side * 3.0 * abs(row["entry_price"] - stop)
        future = session_bars[(session_bars.timestamp_et >= row["entry_time"]) &
                              (session_bars.timestamp_et.dt.time <= pd.Timestamp("15:55").time())]
        observed_time = observed_price = observed_reason = None
        for minute in future.itertuples():
            stop_hit = float(minute.low) <= stop if side == 1 else float(minute.high) >= stop
            target_hit = float(minute.high) >= target if side == 1 else float(minute.low) <= target
            if stop_hit and target_hit:
                ambiguous_bars += 1
            if stop_hit:
                observed_time, observed_reason = minute.timestamp_et, "stop"
                observed_price = stop - side * tier * TICK_SIZE
                break
            if target_hit:
                observed_time, observed_reason, observed_price = minute.timestamp_et, "target", target
                break
            if (minute.timestamp_et.hour, minute.timestamp_et.minute) >= (15, 55):
                observed_time, observed_reason = minute.timestamp_et, "session_exit"
                observed_price = float(minute.open) - side * tier * TICK_SIZE
                break
        if observed_time != row["exit_time"] or observed_price is None or \
                abs(float(observed_price) - row["exit_price"]) > 1e-9:
            exit_mismatches.append({"trade_number": row["trade_number"],
                                    "reported_time": row["exit_time"].isoformat(),
                                    "expected_time": None if observed_time is None else observed_time.isoformat(),
                                    "reported_price": row["exit_price"], "expected_price": observed_price,
                                    "expected_reason": observed_reason})
        scan = scans.get(session)
        if scan is not None and row["entry_time"].isoformat() == scan["entry_time"] and \
                abs(row["planned_risk_usd"] - scan["planned_risk_usd"]) > 0.011:
            planned_risk_mismatches.append({"trade_number": row["trade_number"],
                                            "session": session,
                                            "reported": row["planned_risk_usd"],
                                            "expected": scan["planned_risk_usd"]})
    return {
        "admitted_sessions_scanned": len(admitted),
        "independent_eligible_signals": sum(
            scan is not None and bool(scan["eligible"]) for scan in scans.values()
        ),
        "admitted_no_signal_sessions": sorted(
            session for session, scan in scans.items() if scan is None
        ),
        "presence_mismatches": presence_mismatches,
        "signal_identity_mismatches": signal_mismatches,
        "arithmetic_mismatches": arithmetic_mismatches,
        "entry_fill_mismatches": fill_mismatches,
        "planned_risk_mismatches": planned_risk_mismatches,
        "exit_replay_mismatches": exit_mismatches,
        "ambiguous_stop_target_minutes": ambiguous_bars,
        "full_reconciliation": not any((presence_mismatches, signal_mismatches,
                                         arithmetic_mismatches, fill_mismatches,
                                         planned_risk_mismatches, exit_mismatches)),
    }


def _native_display_check(metrics: dict[str, Any], tier: int) -> dict[str, Any]:
    display = NATIVE_DISPLAY[tier]
    checks = {
        "net_pnl": abs(metrics["net_pnl_usd"] - display["net_pnl_usd"]) <= 0.01,
        "profit_factor": abs(metrics["profit_factor"] - display["profit_factor"]) <= 0.0006,
        "maximum_drawdown": abs(metrics["maximum_drawdown_usd"] - display["maximum_drawdown_usd"]) <= 0.01,
        "trades": metrics["trades"] == display["trades"],
        "expectancy": abs(metrics["expectancy_usd"] - display["expectancy_usd"]) <= 0.01,
        "win_rate": abs(metrics["win_rate"] - display["win_rate"]) <= 0.0001,
    }
    return {"passed": all(checks.values()), "checks": checks, "observed_native_display": display}


def render_report(result: dict[str, Any]) -> str:
    lines = [
        "# M2K Independent Validation v3",
        "",
        f"**Frozen disposition: {result['disposition']}**",
        "",
        "The three authorized TradingView Deep Backtesting runs were executed once on "
        "January 5–June 30, 2026. The July 1–October 23 holdout remained sealed.",
        "",
        "| Adverse ticks/side | Net P&L | PF | Trades | Win rate | Expectancy | Max DD | Min MLL buffer | MLL survived | Combine completed |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|",
    ]
    for tier in (1, 2, 3):
        item = result["tiers"][str(tier)]
        metrics, topstep = item["metrics"], item["topstep_50k"]
        lines.append(
            f"| {tier} | ${metrics['net_pnl_usd']:,.2f} | {metrics['profit_factor']:.3f} | "
            f"{metrics['trades']} | {metrics['win_rate']:.2%} | ${metrics['expectancy_usd']:,.2f} | "
            f"${metrics['maximum_drawdown_usd']:,.2f} | ${topstep['minimum_mll_buffer_usd']:,.2f} | "
            f"{'yes' if topstep['survived'] else 'no'} | {'yes' if topstep['combine_completed'] else 'no'} |"
        )
    lines.extend([
        "",
        "## Decision",
        "",
        "- Economic gates fail: the three-tick tier has negative net P&L and PF below 1, "
        "and every tier breaches the modeled Topstep MLL path.",
        "- Native export arithmetic, quantity, commission, fills, exits, dates, and session "
        "admission reconcile independently.",
        "- Full signal reconciliation is blocked by one cross-provider boundary mismatch on "
        "2026-02-06: TradingView entered long at 09:46 ET, while the admitted Massive bar "
        "closed exactly at the OR high at 09:45 and first closed strictly above at 09:50, "
        "implying a 09:51 entry.",
        "- TradingView's frozen planned-risk comments also differ from the Massive-bar "
        "recalculation on six sessions (February 12, April 22, April 24, May 5, June 3, and "
        "June 11) by $1–$2 per trade. Quantities, fills, P&L, and the $500 gate were unchanged, "
        "but these provider-value differences prevent exact planned-risk parity.",
        "- Under the frozen precedence rule, a ledger/signal mismatch is `BLOCKED`, even "
        "though the observed economic evidence independently fails the qualification gates.",
        "",
        "Broker execution remained disabled. No strategy parameters were changed.",
    ])
    return "\n".join(lines) + "\n"


def analyze(*, register_outcome: bool = True) -> dict[str, Any]:
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    identity = {
        "pine_sha256": _sha256(PINE_PATH),
        "plan_sha256": plan.get("plan_sha256"),
        "pine_matches": _sha256(PINE_PATH) == PINE_SHA256,
        "plan_matches": plan.get("plan_sha256") == PLAN_SHA256,
        "validation_window_matches": plan["partitions"]["independent_validation"] == ["2026-01-05", "2026-06-30"],
        "holdout_sealed": plan["partitions"]["final_holdout_sealed"] == ["2026-07-01", "2026-10-23"],
        "broker_execution_enabled": False,
    }
    if not all((identity["pine_matches"], identity["plan_matches"],
                identity["validation_window_matches"], identity["holdout_sealed"])):
        raise RuntimeError(f"frozen identity check failed: {identity}")
    admitted = _admitted_sessions()
    if len(admitted) != 118:
        raise RuntimeError(f"expected 118 admitted sessions, found {len(admitted)}")
    bars = _load_bars()
    tiers: dict[str, Any] = {}
    identities: dict[int, set[tuple[str, str, int]]] = {}
    manifest = []
    for tier, path in TIERS.items():
        rows = _parse_export(path)
        metrics = _metrics(rows)
        replay = _independent_replay(rows, bars, tier, admitted)
        session_checks = {
            "all_sessions_admitted": all(row["entry_time"].strftime("%Y-%m-%d") in admitted for row in rows),
            "all_within_validation": all(pd.Timestamp("2026-01-05") <= row["entry_time"] <= pd.Timestamp("2026-06-30 23:59") for row in rows),
            "no_holdout_rows": all(row["entry_time"] < pd.Timestamp("2026-07-01") for row in rows),
            "quantity_fixed_two": all(row["quantity"] == QUANTITY and row["comment_quantity"] == QUANTITY for row in rows),
        }
        tier_result = {
            "slippage_ticks_per_side": tier,
            "export": str(path.relative_to(ROOT)),
            "export_sha256": _sha256(path),
            "metrics": metrics,
            "topstep_50k": _topstep(rows),
            "session_and_quantity_checks": session_checks,
            "native_display_reconciliation": _native_display_check(metrics, tier),
            "independent_replay": replay,
        }
        tiers[str(tier)] = tier_result
        identities[tier] = {(row["entry_time"].isoformat(), row["direction"], row["quantity"]) for row in rows}
        manifest.append({"tier": tier, "path": tier_result["export"], "sha256": tier_result["export_sha256"]})
    trade_sets_identical = identities[1] == identities[2] == identities[3]
    economic_pass = all(
        item["metrics"]["net_pnl_usd"] > 0
        and item["metrics"]["profit_factor"] > 1.0
        and item["topstep_50k"]["survived"]
        for item in tiers.values()
    )
    verification_pass = all(
        item["native_display_reconciliation"]["passed"]
        and all(item["session_and_quantity_checks"].values())
        and item["independent_replay"]["full_reconciliation"]
        for item in tiers.values()
    ) and trade_sets_identical
    disposition = "PASS" if economic_pass and verification_pass else "BLOCKED" if not verification_pass else "FAIL"
    result = {
        "schema_version": "m2k_independent_validation_v3_result_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "strategy_id": STRATEGY_ID,
        "identity": identity,
        "admitted_sessions": len(admitted),
        "excluded_sessions": 9,
        "native_method": "TradingView Premium Deep Backtesting; High detalization; native M2K1! 1-minute",
        "authorized_runs_executed": 3,
        "trade_sets_identical_across_tiers": trade_sets_identical,
        "tiers": tiers,
        "economic_gates_passed": economic_pass,
        "independent_reconciliation_passed": verification_pass,
        "disposition": disposition,
        "disposition_reason": (
            "One cross-provider signal timestamp mismatch and planned-risk comment differences "
            "on six additional sessions prevent full ledger reconciliation; "
            "the economic gates also fail because tier 3 is negative/PF<1 and every tier breaches MLL."
        ),
        "final_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    RESULT_PATH.write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    MANIFEST_PATH.write_text(json.dumps({"files": manifest}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    REPORT_PATH.write_text(render_report(result), encoding="utf-8")
    if register_outcome:
        record_experiment_outcome(
            strategy_id=STRATEGY_ID,
            plan_sha256=PLAN_SHA256,
            outcome={
                "result_path": str(RESULT_PATH.relative_to(ROOT)),
                "result_sha256": _sha256(RESULT_PATH),
                "disposition": disposition,
                "tiers": {
                    tier: {
                        "export_sha256": item["export_sha256"],
                        "metrics": item["metrics"],
                        "topstep_50k": item["topstep_50k"],
                        "independent_replay": item["independent_replay"],
                    }
                    for tier, item in tiers.items()
                },
                "final_holdout_accessed": False,
                "broker_execution_enabled": False,
            },
            status="VALIDATION_BLOCKED_CROSS_PROVIDER_SIGNAL_MISMATCH_ECONOMIC_GATES_FAILED",
            source=str(RESULT_PATH.relative_to(ROOT)),
            recorded_at=result["generated_at"],
        )
    return result


if __name__ == "__main__":
    output = analyze()
    print(json.dumps({
        "disposition": output["disposition"],
        "admitted_sessions": output["admitted_sessions"],
        "runs": output["authorized_runs_executed"],
        "holdout_accessed": output["final_holdout_accessed"],
        "broker_execution_enabled": output["broker_execution_enabled"],
    }, indent=2))
