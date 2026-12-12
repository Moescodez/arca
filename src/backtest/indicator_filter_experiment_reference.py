"""Independent reference replay for the frozen NQ indicator-filter experiment.

This module intentionally does not import the production experiment or exploratory
engine.  It reconstructs bars, indicators, signals, fills, and outcomes directly
from the admitted minute files, then compares every session and trade.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/futures/indicator_filter_experiment"
NORMALIZED = ROOT / "data/futures/massive/normalized"
QUALITY = ROOT / "reports/futures"
TICK = 0.25
POINT_VALUE = 20.0


def _load() -> tuple[pd.DataFrame, list[str], set[str]]:
    quality = pd.read_csv(QUALITY / "NQ_session_quality.csv")
    admitted_mask = quality.admitted.map(lambda value: str(value).strip().lower() == "true")
    admitted = quality.loc[admitted_mask, "session_end_date"].astype(str).tolist()
    development = admitted[: int(len(admitted) * 0.50)]
    rolls = pd.read_csv(NORMALIZED / "NQ_roll_calendar.csv")
    roll_mask = rolls.rolled.map(lambda value: str(value).strip().lower() == "true")
    roll_days = set(rolls.loc[roll_mask, "session_end_date"].astype(str))
    minutes = pd.read_csv(NORMALIZED / "NQ_continuous_unadjusted_1min.csv.gz")
    minutes = minutes[minutes.session_end_date.astype(str).isin(development)].copy()
    minutes["timestamp_utc"] = pd.to_datetime(minutes.timestamp_utc, utc=True)
    minutes["timestamp_et"] = minutes.timestamp_utc.dt.tz_convert("America/New_York")
    same_day = minutes.timestamp_et.dt.date.astype(str) == minutes.session_end_date.astype(str)
    clock = minutes.timestamp_et.dt.time
    rth = ((clock >= pd.Timestamp("09:30").time()) &
           (clock < pd.Timestamp("16:00").time()))
    return minutes[same_day & rth].copy(), development, roll_days


def _five_minute(minutes: pd.DataFrame) -> pd.DataFrame:
    work = minutes.sort_values("timestamp_utc").copy()
    work["bucket"] = work.timestamp_et.dt.floor("5min")
    work["price_volume"] = ((work.high + work.low + work.close) / 3.0) * work.volume
    bars = work.groupby("bucket", sort=True).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
        price_volume=("price_volume", "sum"), count=("timestamp_utc", "size"),
    )
    bars = bars[bars["count"] > 0].copy()
    bars["end"] = bars.index + pd.Timedelta(minutes=5)
    bars["vwap"] = bars.price_volume.cumsum() / bars.volume.cumsum()
    return bars


def _summary(day: str, contract: str, minutes: pd.DataFrame, bars: pd.DataFrame) -> dict[str, Any]:
    return {"session": day, "contract": contract,
            "range": float(minutes.high.max() - minutes.low.min()),
            "close": float(minutes.close.iloc[-1]),
            "slots": {stamp.strftime("%H:%M"): float(row.volume)
                      for stamp, row in bars.iterrows()},
            "closes": [float(value) for value in bars.close]}


def _regime(history: list[dict[str, Any]]) -> str:
    if len(history) < 20:
        return "insufficient_history"
    recent = history[-20:]
    if (len(history) >= 100 and
            np.mean([row["range"] for row in recent]) >
            np.median([row["range"] for row in history[-100:]])):
        return "high_volatility"
    closes = np.array([row["close"] for row in recent])
    if closes[-1] > closes.mean() and closes[-1] > closes[-5]:
        return "bull"
    if closes[-1] < closes.mean() and closes[-1] < closes[-5]:
        return "bear"
    return "sideways"


def _scan(bars: pd.DataFrame, history: list[dict[str, Any]], contract: str,
          old_closes: list[float], filters: list[str]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                   (bars.index.time < pd.Timestamp("10:00").time())]
    if len(opening) != 6:
        return None, [{"status": "rejected", "reason": "incomplete_opening_range"}]
    ceiling, floor = float(opening.high.max()), float(opening.low.min())
    closing_history = list(old_closes)
    decisions: list[dict[str, Any]] = []
    for stamp, bar in bars.iterrows():
        closing_history.append(float(bar.close))
        if not (pd.Timestamp("10:05").time() <= bar.end.time() <= pd.Timestamp("11:30").time()):
            continue
        is_long = float(bar.close) >= ceiling + TICK
        is_short = float(bar.close) <= floor - TICK
        if is_long == is_short:
            continue
        direction = "long" if is_long else "short"
        slot = stamp.strftime("%H:%M")
        samples = [float(row["slots"][slot]) for row in history
                   if row["contract"] == contract and slot in row["slots"]]
        baseline = float(np.median(samples[-20:])) if len(samples) >= 20 else None
        rvol = None if baseline in (None, 0.0) else float(bar.volume / baseline)
        sma = float(np.mean(closing_history[-20:])) if len(closing_history) >= 20 else None
        vwap = float(bar.vwap)
        reason = None
        if baseline is None:
            reason = "same_contract_volume_warmup"
        elif float(bar.volume) < baseline:
            reason = "base_volume_confirmation_failed"
        elif "relative_volume_gte_1.5" in filters and rvol < 1.5:
            reason = "elevated_relative_volume_failed"
        elif "long_close_gt_sma20_short_close_lt_sma20" in filters and sma is None:
            reason = "sma20_unavailable"
        elif "long_close_gt_sma20_short_close_lt_sma20" in filters and not (
                (is_long and float(bar.close) > sma) or (is_short and float(bar.close) < sma)):
            reason = "directional_sma20_failed"
        elif "long_close_gt_vwap_short_close_lt_vwap" in filters and not (
                (is_long and float(bar.close) > vwap) or (is_short and float(bar.close) < vwap)):
            reason = "directional_vwap_failed"
        decisions.append({"timestamp": bar.end.tz_convert("UTC").isoformat(),
                          "direction": direction, "decision_close": float(bar.close),
                          "relative_volume": rvol, "sma20": sma, "session_vwap": vwap,
                          "status": "accepted" if reason is None else "rejected", "reason": reason})
        if reason is None:
            return {"direction": direction, "time": bar.end,
                    "stop_extreme": float(bar.low if is_long else bar.high)}, decisions
    if not decisions:
        decisions.append({"status": "no_signal", "reason": "no_opening_range_breakout"})
    return None, decisions


def _execute(minutes: pd.DataFrame, signal: dict[str, Any], slippage: int,
             commission: float, spec_hash: str, regime: str) -> tuple[dict[str, Any] | None, str, bool]:
    direction = signal["direction"]
    sign = 1 if direction == "long" else -1
    after = minutes[minutes.timestamp_et >= signal["time"]]
    if after.empty:
        return None, "entry_data_unavailable", False
    first = after.iloc[0]
    entry = float(first.open) + sign * TICK * slippage
    extreme = float(signal["stop_extreme"])
    if sign == 1:
        stop = math.floor((extreme - TICK + 1e-9) / TICK) * TICK
    else:
        stop = math.ceil((extreme + TICK - 1e-9) / TICK) * TICK
    risk_points = sign * (entry - stop)
    stop_fill = stop - sign * TICK * slippage
    risk_usd = abs(entry - stop_fill) * POINT_VALUE + commission
    if risk_points <= 0:
        return None, "nonpositive_risk", False
    if risk_usd > 500.0:
        return None, "risk_cap", False
    raw_target = entry + sign * 2.0 * risk_points
    if sign == 1:
        target = math.floor((raw_target + 1e-9) / TICK) * TICK
    else:
        target = math.ceil((raw_target - 1e-9) / TICK) * TICK
    exit_price = exit_time = exit_reason = None
    ambiguous = False
    for row in after.itertuples():
        ambiguous = ambiguous or bool((float(row.low) <= stop and float(row.high) >= target)
                                      if sign == 1 else
                                      (float(row.high) >= stop and float(row.low) <= target))
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price = float(row.open) - sign * TICK * slippage
            exit_time, exit_reason = row.timestamp_utc, "session_exit"
            break
        if sign == 1:
            if float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - TICK * slippage, "gap_stop"
            elif float(row.low) <= stop:
                exit_price, exit_reason = stop - TICK * slippage, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target - TICK * slippage, "target"
        else:
            if float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + TICK * slippage, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + TICK * slippage, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target + TICK * slippage, "target"
        if exit_price is not None:
            exit_time = row.timestamp_utc
            break
    if exit_price is None:
        return None, "exit_data_unavailable", ambiguous
    net = sign * (float(exit_price) - entry) * POINT_VALUE - commission
    trade = {"candidate_id": "explore-opening-range-continuation-v1",
             "spec_sha256": spec_hash, "product": "NQ",
             "contract": str(first.selected_contract),
             "session_end_date": str(first.session_end_date), "regime": regime,
             "direction": direction, "signal_time": signal["time"].tz_convert("UTC").isoformat(),
             "entry_time": first.timestamp_utc.isoformat(), "entry_price": entry,
             "stop_price": stop, "target_price": target, "exit_time": exit_time.isoformat(),
             "exit_price": float(exit_price), "exit_reason": str(exit_reason),
             "initial_risk_usd": risk_usd, "net_pnl_usd": net, "net_r": net / risk_usd}
    return trade, "trade_closed", ambiguous


def _reference_cells(plan: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    frame, sessions, rolls = _load()
    session_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    for scenario, cost in plan["cost_scenarios"].items():
        for configuration, filters in plan["configurations"].items():
            history: list[dict[str, Any]] = []
            closes: dict[str, list[float]] = {}
            equity = peak = 0.0
            breached = False
            for day in sessions:
                minutes = frame[frame.session_end_date.astype(str).eq(day)].sort_values("timestamp_utc")
                if minutes.empty:
                    continue
                contract = str(minutes.selected_contract.iloc[0])
                bars = _five_minute(minutes)
                summary = _summary(day, contract, minutes, bars)
                if day in rolls:
                    session_rows.append({"configuration": configuration, "scenario": scenario,
                                         "session": day, "eligible_session": False,
                                         "status": "excluded", "reason": "roll_session",
                                         "net_pnl_usd": None, "decisions": [], "trade": None,
                                         "ambiguous_bar": False})
                    continue
                signal, decisions = _scan(bars, history, contract, closes.get(contract, []), filters)
                trade, status, ambiguous = None, "no_signal", False
                if signal is not None and breached:
                    status = "trailing_drawdown_account_closed"
                elif signal is not None:
                    trade, status, ambiguous = _execute(
                        minutes, signal, int(cost["slippage_ticks"]), float(cost["commission"]),
                        plan["base_strategy_sha256"], _regime(history))
                if trade is not None:
                    trade_rows.append({"configuration": configuration, "scenario": scenario, **trade})
                    equity += float(trade["net_pnl_usd"])
                    peak = max(peak, equity)
                    breached = peak - equity > 2000.0
                session_rows.append({"configuration": configuration, "scenario": scenario,
                                     "session": day, "eligible_session": True, "status": status,
                                     "reason": None if trade is not None else status,
                                     "net_pnl_usd": 0.0 if trade is None else trade["net_pnl_usd"],
                                     "decisions": decisions, "trade": trade,
                                     "ambiguous_bar": ambiguous})
                history.append(summary)
                closes.setdefault(contract, []).extend(summary["closes"])
    return session_rows, trade_rows


def _same(left: Any, right: Any, tolerance: float = 1e-9) -> bool:
    if left is None or (isinstance(left, float) and math.isnan(left)):
        return right is None or (isinstance(right, float) and math.isnan(right))
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) <= tolerance
    return left == right


def _compare_decisions(reference: list[dict[str, Any]], production: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    if len(reference) != len(production):
        return [f"decision_count:{len(reference)}!={len(production)}"]
    keys = ("timestamp", "direction", "decision_close", "relative_volume", "sma20",
            "session_vwap", "status", "reason")
    for index, (left, right) in enumerate(zip(reference, production)):
        for key in keys:
            if not _same(left.get(key), right.get(key)):
                errors.append(f"decision[{index}].{key}:{left.get(key)}!={right.get(key)}")
    return errors


def verify() -> dict[str, Any]:
    plan = json.loads((OUT / "frozen_plan.json").read_text(encoding="utf-8"))
    production = pd.read_csv(OUT / "sessions.csv")
    reference_rows, reference_trades = _reference_cells(plan)
    production_by_key = {(row.configuration, row.scenario, str(row.session)): row
                         for row in production.itertuples(index=False)}
    false_negatives = false_positives = timestamp_mismatches = execution_mismatches = 0
    details: list[dict[str, Any]] = []
    trade_keys = ("contract", "session_end_date", "direction", "signal_time", "entry_time",
                  "entry_price", "stop_price", "target_price", "exit_time", "exit_price",
                  "exit_reason", "initial_risk_usd", "net_pnl_usd", "net_r")
    for reference in reference_rows:
        key = (reference["configuration"], reference["scenario"], reference["session"])
        row = production_by_key.get(key)
        errors: list[str] = []
        if row is None:
            false_negatives += 1
            details.append({"key": key, "errors": ["missing_production_session"]})
            continue
        if reference["status"] != row.status:
            errors.append(f"status:{reference['status']}!={row.status}")
        if not _same(reference["net_pnl_usd"], row.net_pnl_usd):
            errors.append(f"net_pnl:{reference['net_pnl_usd']}!={row.net_pnl_usd}")
        production_decisions = json.loads(row.setup_decisions_json) if isinstance(row.setup_decisions_json, str) else []
        decision_errors = _compare_decisions(reference["decisions"], production_decisions)
        errors.extend(decision_errors)
        if any("timestamp" in error for error in decision_errors):
            timestamp_mismatches += 1
        production_trade = json.loads(row.trade_json) if isinstance(row.trade_json, str) else None
        if reference["trade"] is None and production_trade is not None:
            false_positives += 1
            errors.append("production_trade_without_reference_trade")
        elif reference["trade"] is not None and production_trade is None:
            false_negatives += 1
            errors.append("reference_trade_missing_in_production")
        elif reference["trade"] is not None:
            for field in trade_keys:
                if not _same(reference["trade"].get(field), production_trade.get(field)):
                    errors.append(f"trade.{field}:{reference['trade'].get(field)}!={production_trade.get(field)}")
            if any(error.startswith("trade.") for error in errors):
                execution_mismatches += 1
        if errors:
            details.append({"key": key, "errors": errors})
    reference_keys = {(row["configuration"], row["scenario"], row["session"])
                      for row in reference_rows}
    extra = sorted(set(production_by_key) - reference_keys)
    false_positives += len(extra)
    pd.DataFrame(reference_trades).to_csv(OUT / "reference_trades.csv", index=False)
    ledger_bytes = (OUT / "reference_trades.csv").read_bytes()
    payload = {"schema_version": "indicator_filter_reference_verification_v1",
               "plan_sha256": plan["plan_sha256"], "reference_sessions": len(reference_rows),
               "reference_trades": len(reference_trades), "false_negatives": false_negatives,
               "false_positives": false_positives, "timestamp_mismatches": timestamp_mismatches,
               "execution_mismatches": execution_mismatches,
               "decision_or_field_mismatch_sessions": len(details),
               "extra_production_sessions": [list(key) for key in extra],
               "ambiguous_bar_trades": sum(bool(row["ambiguous_bar"]) for row in reference_rows),
               "reference_trade_ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
               "status": "EXACT_MATCH" if not details and not extra else "MISMATCH",
               "mismatch_details": details[:100], "broker_execution_enabled": False}
    (OUT / "reference_verification.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    result = verify()
    print(json.dumps(result, indent=2))
    if result["status"] != "EXACT_MATCH":
        raise SystemExit(1)
