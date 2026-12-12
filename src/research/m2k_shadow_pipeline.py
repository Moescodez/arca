"""End-of-day research-shadow replay for the frozen M2K validation v3 strategy.

This module has no broker connection or order authority. It consumes only a
completed, admitted RTH session and records the causal signal lifecycle in the
existing prospective checksum chain.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

from src.backtest.futures_acquisition import MassiveClient, ROOT
from src.research.experiment_registry import register_experiment
from src.research.integrity_limits import integrity_limit
from src.research.prospective_futures_collector import (
    START as PROSPECTIVE_START,
    _atomic_write_json,
    _catchup_sessions,
    _fetch,
    _hash,
    _latest_complete_session,
    _ledger_rows_unlocked,
    _normalize,
    _select_contract,
    append_event,
)
from src.utils.log_sanitize import mask_secrets

STRATEGY_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v3"
PINE_SHA256 = "be61f12a15ca0f314d30652aedde5fbb62713a981b67813c8496997e93f4eca5"
PLAN_SHA256 = "1f62c3922fad65505459d7364bdfe9d168f27cb2c8240a559a2c8f6b917d952a"
PINE_PATH = ROOT / "tradingview/pine/thesisforge_m2k_validation_v3.pine"
PLAN_PATH = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1/route_b_preregistration_v3.json"
REPORT = ROOT / "reports/futures/prospective/m2k_shadow_status.json"
STATE = ROOT / "data/futures/prospective/m2k_shadow_state.json"
VALIDATION_RESULT = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1/v3_validation_result_v2.json"
VALIDATION_RESULT_V1 = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1/v3_validation_result.json"
START = max(PROSPECTIVE_START, date(2026, 10, 26))

QUANTITY = 2
POINT_VALUE = 5.0
TICK_SIZE = 0.10
SLIPPAGE_TICKS = 1
COMMISSION_PER_CONTRACT_PER_SIDE = 0.61
MAX_INITIAL_RISK_USD = 500.0
STARTING_BALANCE = 50_000.0
INITIAL_MLL_FLOOR = 48_000.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_frozen_identity() -> dict[str, Any]:
    pine_sha = _sha256(PINE_PATH)
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    checks = {
        "pine_sha256": pine_sha == PINE_SHA256,
        "plan_sha256": plan.get("plan_sha256") == PLAN_SHA256,
        "broker_execution_disabled": plan.get("broker_execution_enabled") is False,
        "validation_window_unchanged": plan.get("partitions", {}).get("independent_validation")
        == ["2026-01-05", "2026-06-30"],
        "holdout_sealed": plan.get("final_holdout", {}).get("access_authorized_by_this_plan") is False,
        "admitted_sessions": plan.get("causal_data_admission", {}).get("admitted_sessions") == 118,
    }
    if not all(checks.values()):
        raise RuntimeError(f"frozen M2K identity check failed: {checks}")
    return {"status": "MATCH", "checks": checks, "pine_sha256": pine_sha,
            "plan_sha256": plan["plan_sha256"]}


def _validation_disposition() -> str:
    result_path = VALIDATION_RESULT if VALIDATION_RESULT.exists() else VALIDATION_RESULT_V1
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "NO_VERIFIED_RESULT_RECEIPT"
    return str(result.get("disposition") or "UNKNOWN")


def _shadow_rows() -> list[dict[str, Any]]:
    return [
        row for row in _ledger_rows_unlocked()
        if row.get("event_type") == "m2k_shadow_session"
    ]


def _select_admitted_contract(client: MassiveClient, session: date) -> tuple[str | None, pd.DataFrame | None, list[dict[str, Any]], list[str], dict[str, float]]:
    candidates = _select_contract("M2K", session)
    fetched: list[tuple[str, pd.DataFrame]] = []
    receipts: list[dict[str, Any]] = []
    issues: list[str] = []
    for ticker in candidates:
        rows, receipt = _fetch(client, ticker, session)
        frame, defects = _normalize(rows, ticker, session)
        receipts.append(receipt)
        if frame is None:
            issues.extend(f"{ticker}:{defect}" for defect in defects)
        else:
            fetched.append((ticker, frame))
    if not fetched:
        return None, None, receipts, issues or ["no_admitted_contract"], {}
    selected = fetched[0]
    prior = [row for row in _shadow_rows() if row.get("contract")]
    if prior and len(fetched) == 2:
        prior_volumes = prior[-1].get("candidate_rth_volume") or {}
        if all(ticker in prior_volumes for ticker, _ in fetched):
            selected = max(fetched, key=lambda pair: float(prior_volumes[pair[0]]))
    volumes = {ticker: float(frame.volume.sum()) for ticker, frame in fetched}
    return selected[0], selected[1], receipts, issues, volumes


def _opening_range_signal(minutes: pd.DataFrame) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
    frame = minutes.sort_values("timestamp_utc").copy()
    clock = frame.timestamp_et.dt.time
    opening = frame[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("09:45").time())]
    lifecycle = [{"state": "market_session_admission", "status": "admitted", "rth_bars": len(frame)}]
    if len(opening) != 15:
        lifecycle.append({"state": "opening_range", "status": "rejected", "reason": "opening_range_bar_count"})
        return None, lifecycle, "opening_range_bar_count"
    high, low = float(opening.high.max()), float(opening.low.min())
    lifecycle.append({"state": "opening_range", "status": "complete", "high": high, "low": low,
                      "available_at": (opening.timestamp_utc.max() + pd.Timedelta(minutes=1)).isoformat()})
    candidates = frame[(frame.timestamp_et.dt.time >= pd.Timestamp("09:45").time()) &
                       (frame.timestamp_et.dt.time < pd.Timestamp("11:00").time())]
    for index, row in candidates.iterrows():
        direction = 1 if float(row.close) > high else -1 if float(row.close) < low else 0
        if direction:
            decision_time = row.timestamp_utc + pd.Timedelta(minutes=1)
            signal = {"direction": "long" if direction == 1 else "short", "side": direction,
                      "bar_index": int(index), "signal_close": float(row.close),
                      "signal_bar_open_time_utc": row.timestamp_utc.isoformat(),
                      "decision_time_utc": decision_time.isoformat(),
                      "stop_price": low if direction == 1 else high,
                      "opening_range_high": high, "opening_range_low": low}
            lifecycle.append({"state": "breakout_detection", "status": "confirmed", **signal})
            return signal, lifecycle, None
    lifecycle.append({"state": "breakout_detection", "status": "no_signal",
                      "reason": "no_confirmed_breakout_before_11_et"})
    return None, lifecycle, "no_confirmed_breakout_before_11_et"


def _planned_risk(signal: dict[str, Any]) -> float:
    per_contract = (
        abs(float(signal["signal_close"]) - float(signal["stop_price"])) * POINT_VALUE
        + 2 * SLIPPAGE_TICKS * TICK_SIZE * POINT_VALUE
        + 2 * COMMISSION_PER_CONTRACT_PER_SIDE
    )
    return QUANTITY * per_contract


def _simulate_trade(minutes: pd.DataFrame, signal: dict[str, Any]) -> dict[str, Any]:
    side = int(signal["side"])
    decision = pd.Timestamp(signal["decision_time_utc"])
    future = minutes[minutes.timestamp_utc >= decision].sort_values("timestamp_utc")
    if future.empty:
        raise RuntimeError("no next-bar entry is available")
    entry_row = future.iloc[0]
    entry = float(entry_row.open) + side * SLIPPAGE_TICKS * TICK_SIZE
    stop = float(signal["stop_price"])
    risk_points = abs(entry - stop)
    target = entry + side * 3.0 * risk_points
    minimum_unrealized = 0.0
    exit_price = exit_reason = exit_time = None
    for row in future.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price = float(row.open) - side * SLIPPAGE_TICKS * TICK_SIZE
            exit_reason, exit_time = "session_exit", row.timestamp_utc
            minimum_unrealized = min(minimum_unrealized, side * (exit_price - entry) * POINT_VALUE * QUANTITY)
            break
        adverse = float(row.low) if side == 1 else float(row.high)
        minimum_unrealized = min(minimum_unrealized, side * (adverse - entry) * POINT_VALUE * QUANTITY)
        if side == 1:
            if float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - TICK_SIZE, "gap_stop"
            elif float(row.low) <= stop:
                exit_price, exit_reason = stop - TICK_SIZE, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target, "target"
        else:
            if float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + TICK_SIZE, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + TICK_SIZE, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target, "target"
        if exit_price is not None:
            exit_time = row.timestamp_utc
            minimum_unrealized = min(minimum_unrealized, side * (exit_price - entry) * POINT_VALUE * QUANTITY)
            break
    if exit_price is None or exit_time is None:
        raise RuntimeError("position has no stop, target, or 15:55 exit")
    commission = 2 * QUANTITY * COMMISSION_PER_CONTRACT_PER_SIDE
    gross = side * (float(exit_price) - entry) * POINT_VALUE * QUANTITY
    planned_risk = _planned_risk(signal)
    net = gross - commission
    return {
        "direction": signal["direction"], "quantity": QUANTITY,
        "signal_time": signal["decision_time_utc"], "entry_time": entry_row.timestamp_utc.isoformat(),
        "entry_price": entry, "stop_price": stop, "target_price": target,
        "exit_time": exit_time.isoformat(), "exit_price": float(exit_price), "exit_reason": exit_reason,
        "gross_pnl_usd": gross, "commission_usd": commission, "net_pnl_usd": net,
        "planned_initial_risk_usd": planned_risk, "net_r": net / planned_risk,
        "minimum_unrealized_pnl_usd": minimum_unrealized,
        "slippage_ticks_per_side": SLIPPAGE_TICKS,
    }


def _verify_trade_independently(trade: dict[str, Any], minutes: pd.DataFrame) -> bool:
    side = 1 if trade["direction"] == "long" else -1
    entry = float(trade["entry_price"])
    stop, target = float(trade["stop_price"]), float(trade["target_price"])
    future = minutes[minutes.timestamp_utc >= pd.Timestamp(trade["entry_time"])].sort_values("timestamp_utc")
    observed_price = observed_reason = observed_time = None
    for row in future.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            observed_price = float(row.open) - side * TICK_SIZE
            observed_reason, observed_time = "session_exit", row.timestamp_utc
            break
        if side == 1:
            if float(row.open) <= stop:
                observed_price, observed_reason = float(row.open) - TICK_SIZE, "gap_stop"
            elif float(row.low) <= stop:
                observed_price, observed_reason = stop - TICK_SIZE, "stop"
            elif float(row.high) >= target:
                observed_price, observed_reason = target, "target"
        else:
            if float(row.open) >= stop:
                observed_price, observed_reason = float(row.open) + TICK_SIZE, "gap_stop"
            elif float(row.high) >= stop:
                observed_price, observed_reason = stop + TICK_SIZE, "stop"
            elif float(row.low) <= target:
                observed_price, observed_reason = target, "target"
        if observed_price is not None:
            observed_time = row.timestamp_utc
            break
    commission = 2 * QUANTITY * COMMISSION_PER_CONTRACT_PER_SIDE
    expected_net = side * (float(observed_price) - entry) * POINT_VALUE * QUANTITY - commission if observed_price is not None else None
    return bool(
        observed_price is not None
        and abs(float(observed_price) - float(trade["exit_price"])) < 1e-9
        and observed_reason == trade["exit_reason"]
        and observed_time.isoformat() == trade["exit_time"]
        and abs(float(expected_net) - float(trade["net_pnl_usd"])) < 1e-9
    )


def topstep_summary(rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    events = rows if rows is not None else _shadow_rows()
    trades = sorted((row["simulated_trade"] for row in events if row.get("simulated_trade")),
                    key=lambda row: row["entry_time"])
    balance, floor = STARTING_BALANCE, INITIAL_MLL_FLOOR
    min_buffer = balance - floor
    breach = None
    daily: dict[str, float] = {}
    for trade in trades:
        session = str(trade["entry_time"])[:10]
        intraday_equity = balance + float(trade.get("minimum_unrealized_pnl_usd", 0.0))
        buffer = intraday_equity - floor
        min_buffer = min(min_buffer, buffer)
        if breach is None and buffer <= 0:
            breach = {"timestamp": trade["entry_time"], "buffer_usd": buffer}
        pnl = float(trade["net_pnl_usd"])
        balance += pnl
        daily[session] = daily.get(session, 0.0) + pnl
        floor = max(floor, min(STARTING_BALANCE, balance - 2_000.0))
    profit = balance - STARTING_BALANCE
    largest_positive = max([value for value in daily.values() if value > 0] or [0.0])
    consistency = bool(profit > 0 and largest_positive <= 0.55 * profit)
    objective = bool(profit >= 3_000.0)
    evaluated = bool(trades)
    return {
        "modeled_account": "Topstep 50K Trading Combine research model",
        "evaluation_status": "EVALUATED" if evaluated else "NOT_EVALUATED_NO_TRADES",
        "ending_balance_usd": balance, "net_profit_usd": profit,
        "current_mll_floor_usd": floor, "minimum_mll_buffer_usd": min_buffer,
        "first_breach": breach, "survived": (breach is None) if evaluated else None,
        "profit_objective_achieved": objective, "consistency_55_percent_met": consistency,
        "combine_completed": bool(objective and consistency and breach is None),
        "trade_count": len(trades), "broker_execution_enabled": False,
    }


def collect_session(client: MassiveClient, session: date) -> dict[str, Any]:
    if session < START:
        raise ValueError(f"M2K shadow cannot observe sessions before {START}")
    for row in _shadow_rows():
        if row.get("session") == str(session):
            return {"session": str(session), "status": "duplicate_skipped", "appended": False,
                    "observation_id": row["observation_id"], "issues": []}
    contract, minutes, receipts, issues, volumes = _select_admitted_contract(client, session)
    if contract is None or minutes is None:
        result = {"event_type": "m2k_shadow_rejection", "session": str(session), "product": "M2K",
                  "status": "data_unavailable", "issues": issues, "source_receipts": receipts,
                  "recorded_at": datetime.now(timezone.utc).isoformat(), "broker_execution_enabled": False}
        result["observation_id"] = _hash({"type": result["event_type"], "session": str(session),
                                           "issues": issues, "receipts": receipts})
        result["appended"] = append_event(result)
        return result
    signal, lifecycle, failure = _opening_range_signal(minutes)
    trade = None
    status = "no_signal" if signal is None else "signal_rejected"
    planned = None if signal is None else _planned_risk(signal)
    if signal is not None:
        lifecycle.append({"state": "strategy_eligibility", "status": "eligible" if planned <= MAX_INITIAL_RISK_USD else "rejected",
                          "planned_initial_risk_usd": planned, "maximum_initial_risk_usd": MAX_INITIAL_RISK_USD})
        if planned <= MAX_INITIAL_RISK_USD:
            trade = _simulate_trade(minutes, signal)
            status, failure = "completed_simulated_trade", None
            lifecycle.extend([
                {"state": "simulated_order", "status": "eligible", "quantity": QUANTITY},
                {"state": "simulated_fill", "status": "filled", "timestamp": trade["entry_time"],
                 "price": trade["entry_price"]},
                {"state": "simulated_exit", "status": "closed", "timestamp": trade["exit_time"],
                 "price": trade["exit_price"], "reason": trade["exit_reason"]},
            ])
        else:
            failure = "maximum_initial_risk_exceeded"
    event = {
        "event_type": "m2k_shadow_session",
        "observation_id": _hash({"strategy": PINE_SHA256, "plan": PLAN_SHA256,
                                  "session": str(session), "contract": contract}),
        "recorded_at": datetime.now(timezone.utc).isoformat(), "mode": "HISTORICAL_SHADOW_REPLAY",
        "product": "M2K", "contract": contract, "session": str(session), "status": status,
        "first_failing_condition": failure, "signal": signal, "planned_initial_risk_usd": planned,
        "simulated_trade": trade, "lifecycle": lifecycle, "source_receipts": receipts,
        "candidate_rth_volume": volumes, "issues": issues,
        "strategy_id": STRATEGY_ID, "strategy_sha256": PINE_SHA256, "plan_sha256": PLAN_SHA256,
        "trade_verification": "NOT_APPLICABLE" if trade is None else (
            "MATCH" if _verify_trade_independently(trade, minutes) else "MISMATCH"),
        "broker_execution_enabled": False, "order_actions": 0,
    }
    event["account_state_after"] = topstep_summary(_shadow_rows() + [event])
    event["lifecycle"].append({
        "state": "account_loss_limit",
        "status": "breached" if event["account_state_after"]["first_breach"] else "within_limit",
        "minimum_mll_buffer_usd": event["account_state_after"]["minimum_mll_buffer_usd"],
    })
    event["appended"] = append_event(event)
    return event


def daily_collect(as_of: date | None = None) -> dict[str, Any]:
    identity = verify_frozen_identity()
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    register_experiment(
        hypothesis="Prospective research-shadow observation of the frozen M2K v3 strategy; no profitability claim",
        strategy_id=STRATEGY_ID, spec_sha256=PINE_SHA256,
        parameters={"plan_sha256": PLAN_SHA256, "mode": "HISTORICAL_SHADOW_REPLAY",
                    "quantity": QUANTITY, "slippage_ticks_per_side": SLIPPAGE_TICKS},
        instrument="M2K", timeframe="1min", partition="prospective_after_2026-10-23",
        status="PREREGISTERED_RESEARCH_SHADOW_ONLY", timestamp="2026-10-26T00:00:00-04:00",
        outcome=None, source="src/research/m2k_shadow_pipeline.py",
    )
    target = as_of or _latest_complete_session(datetime.now(timezone.utc).astimezone())
    sessions = [target] if as_of is not None else [row for row in _catchup_sessions(target) if row >= START]
    accepted = {row["session"] for row in _shadow_rows()}
    pending = [row for row in sessions if str(row) not in accepted][:10]
    results: list[dict[str, Any]] = []
    if pending:
        load_dotenv(ROOT / ".env")
        key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or ""
        if not key:
            results.append({"status": "provider_failure", "issues": ["missing_massive_api_key"]})
        else:
            client = MassiveClient(key)
            for session in pending:
                try:
                    results.append(collect_session(client, session))
                except Exception as exc:
                    results.append({"session": str(session), "status": "provider_failure",
                                    "issues": [mask_secrets(f"{type(exc).__name__}:{exc}")]})
    rows = _shadow_rows()
    account = topstep_summary(rows)
    report = {
        "schema_version": "m2k_research_shadow_status_v1", "generated_at": datetime.now(timezone.utc).isoformat(),
        "qualification": "RESEARCH_SHADOW_ONLY", "validation_status": _validation_disposition(),
        "validation_integrity": integrity_limit(VALIDATION_RESULT if VALIDATION_RESULT.exists() else VALIDATION_RESULT_V1),
        "mode": "HISTORICAL_SHADOW_REPLAY", "target_session": str(target),
        "new_results": results, "observation_count": len(rows),
        "completed_simulated_trades": sum(row.get("simulated_trade") is not None for row in rows),
        "identity": identity, "account": account,
        "holdout": "SEALED_UNTOUCHED", "broker_execution_enabled": False,
        "unresolved_issues": [issue for row in results for issue in row.get("issues", [])],
    }
    _atomic_write_json(REPORT, report)
    _atomic_write_json(STATE, {"status": "COMPLETED", "completed_at": report["generated_at"],
                               "target_session": str(target), "report_sha256": _sha256(REPORT),
                               "broker_execution_enabled": False})
    return report


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="completed session date YYYY-MM-DD")
    args = parser.parse_args()
    result = daily_collect(date.fromisoformat(args.date) if args.date else None)
    print(json.dumps(result, indent=2, default=str, allow_nan=False))
    if result.get("unresolved_issues"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
