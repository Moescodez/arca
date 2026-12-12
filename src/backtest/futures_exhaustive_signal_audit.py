"""Independent exhaustive signal and execution audit for frozen futures candidates.

This scanner intentionally does not import the production backtest module or
its helpers. It reads admitted raw research bars, evaluates every eligible
five-minute setup in the visible 50/25 partitions, and compares its expected
trade ledger with the production ledger. The final 25% is filtered out before
bar aggregation or signal evaluation.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.futures_candidate_specs import build_futures_candidate_specs


TICK = 0.25
POINT_VALUE = {"ES": 50.0, "NQ": 20.0}
PRODUCTION_LEDGER = REPORT_ROOT / "futures_candidate_trades_development_validation.csv"


@dataclass
class ReferenceTrade:
    candidate_id: str
    product: str
    contract: str
    session_end_date: str
    split: str
    direction: str
    signal_time: str
    entry_time: str
    entry_price: float
    stop_price: float
    target_price: float
    exit_time: str
    exit_price: float
    exit_reason: str
    initial_risk_usd: float
    gross_pnl_usd: float
    net_pnl_usd: float
    net_r: float


def _visible_context(product: str) -> tuple[pd.DataFrame, list[str], dict[str, str], set[str]]:
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    admitted = quality.loc[quality.admitted.astype(bool), "session_end_date"].astype(str).tolist()
    first, second = int(len(admitted) * .50), int(len(admitted) * .75)
    visible = admitted[:second]
    splits = {day: "development" for day in admitted[:first]}
    splits.update({day: "validation" for day in admitted[first + 1:second]})
    rolls = pd.read_csv(NORMALIZED_ROOT / f"{product}_roll_calendar.csv")
    roll_days = set(rolls.loc[rolls.rolled.astype(bool), "session_end_date"].astype(str))
    raw = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    raw = raw[raw.session_end_date.astype(str).isin(set(visible))].copy()
    raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
    raw["timestamp_et"] = raw.timestamp_utc.dt.tz_convert("America/New_York")
    local_day = raw.timestamp_et.dt.date.astype(str)
    clock = raw.timestamp_et.dt.time
    raw = raw[(local_day == raw.session_end_date.astype(str)) &
              (clock >= pd.Timestamp("09:30").time()) &
              (clock < pd.Timestamp("16:00").time())].copy()
    return raw, visible, splits, roll_days


def _bars5(minutes: pd.DataFrame) -> pd.DataFrame:
    bars = minutes.set_index("timestamp_et").resample("5min", origin="start_day").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
    ).dropna()
    bars["end"] = bars.index + pd.Timedelta(minutes=5)
    return bars


def _volume_ratio(history: list[dict[str, Any]], contract: str, slot: str, volume: float) -> tuple[float | None, int]:
    observed = [float(day["slots"][slot]) for day in history
                if day["contract"] == contract and slot in day["slots"]]
    if len(observed) < 20:
        return None, len(observed)
    denominator = float(np.median(observed[-20:]))
    return (volume / denominator if denominator > 0 else None), len(observed)


def _all_signals(candidate: str, bars: pd.DataFrame, history: list[dict[str, Any]], contract: str) -> tuple[list[dict[str, Any]], str]:
    if len(history) < 20:
        return [], "global_20_session_warmup"
    prior = next((day for day in reversed(history) if day["contract"] == contract), None)
    if candidate != "opening-range-contraction-volume-breakout-v1" and prior is None:
        return [], "no_prior_same_contract_reference"
    signals: list[dict[str, Any]] = []
    had_geometry = had_baseline = had_volume = False
    if candidate == "prior-session-polarity-retest-v1":
        window = bars[(bars.end.dt.time >= pd.Timestamp("09:50").time()) &
                      (bars.end.dt.time <= pd.Timestamp("11:00").time())]
        for offset, (stamp, bar) in enumerate(window.iterrows()):
            for direction, level in (("long", prior["high"]), ("short", prior["low"])):
                breakout = float(bar.close) >= level + TICK if direction == "long" else float(bar.close) <= level - TICK
                if not breakout:
                    continue
                had_geometry = True
                ratio, count = _volume_ratio(history, contract, stamp.strftime("%H:%M"), float(bar.volume))
                if ratio is None:
                    continue
                had_baseline = True
                if ratio < 1.30:
                    continue
                had_volume = True
                for _, retest in window.iloc[offset + 1:offset + 7].iterrows():
                    valid = (float(retest.low) <= level and float(retest.close) >= level) if direction == "long" else (float(retest.high) >= level and float(retest.close) <= level)
                    if valid and retest.end.time() <= pd.Timestamp("11:30").time():
                        signals.append({"direction": direction, "signal_time": retest.end,
                                        "stop_extreme": float(retest.low if direction == "long" else retest.high),
                                        "origin_time": bar.end, "volume_ratio": ratio, "baseline_count": count})
                        break
    elif candidate == "opening-range-contraction-volume-breakout-v1":
        opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                       (bars.index.time < pd.Timestamp("10:00").time())]
        if len(opening) != 6:
            return [], "incomplete_opening_range"
        high, low = float(opening.high.max()), float(opening.low.min())
        window = bars[(bars.end.dt.time >= pd.Timestamp("10:05").time()) &
                      (bars.end.dt.time <= pd.Timestamp("11:30").time())]
        for stamp, bar in window.iterrows():
            previous = bars[bars.index < stamp].tail(4)
            if len(previous) != 4:
                continue
            prior_close = previous.close.shift(1)
            true_ranges = pd.concat([previous.high - previous.low,
                                     (previous.high - prior_close).abs(),
                                     (previous.low - prior_close).abs()], axis=1).max(axis=1).iloc[-3:].to_numpy(float)
            contracted = true_ranges[0] > true_ranges[1] > true_ranges[2] and true_ranges[2] <= .60 * true_ranges[0]
            direction = "long" if float(bar.close) >= high + TICK else "short" if float(bar.close) <= low - TICK else None
            if not contracted or direction is None:
                continue
            had_geometry = True
            ratio, count = _volume_ratio(history, contract, stamp.strftime("%H:%M"), float(bar.volume))
            if ratio is None:
                continue
            had_baseline = True
            if ratio < 1.50:
                continue
            had_volume = True
            signals.append({"direction": direction, "signal_time": bar.end,
                            "stop_extreme": float(bar.low if direction == "long" else bar.high),
                            "origin_time": bar.end, "volume_ratio": ratio, "baseline_count": count})
    else:
        window = bars[(bars.end.dt.time >= pd.Timestamp("09:50").time()) &
                      (bars.end.dt.time <= pd.Timestamp("11:30").time())]
        for stamp, bar in window.iterrows():
            failed_high = float(bar.high) >= prior["high"] + TICK and float(bar.close) <= prior["high"] - TICK
            failed_low = float(bar.low) <= prior["low"] - TICK and float(bar.close) >= prior["low"] + TICK
            if failed_high == failed_low:
                continue
            had_geometry = True
            ratio, count = _volume_ratio(history, contract, stamp.strftime("%H:%M"), float(bar.volume))
            if ratio is None:
                continue
            had_baseline = True
            if ratio < 1.30:
                continue
            had_volume = True
            direction = "short" if failed_high else "long"
            signals.append({"direction": direction, "signal_time": bar.end,
                            "stop_extreme": float(bar.high if failed_high else bar.low),
                            "origin_time": bar.end, "volume_ratio": ratio, "baseline_count": count})
    signals.sort(key=lambda row: (row["signal_time"], row["direction"]))
    if signals:
        return signals, "signal"
    if had_geometry and not had_baseline:
        return [], "same_contract_volume_warmup"
    if had_baseline and not had_volume:
        return [], "volume_threshold"
    if had_volume:
        return [], "entry_pattern_missing"
    return [], "setup_geometry_missing"


def _reference_execute(candidate: str, product: str, contract: str, day: str, split: str,
                       minutes: pd.DataFrame, signal: dict[str, Any]) -> ReferenceTrade | tuple[None, str, dict[str, Any]]:
    direction, signal_time = signal["direction"], signal["signal_time"]
    sign = 1 if direction == "long" else -1
    after = minutes[minutes.timestamp_et >= signal_time]
    if after.empty:
        return None, "entry_data_unavailable", {}
    entry_row = after.iloc[0]
    entry = float(entry_row.open) + sign * TICK
    extreme = float(signal["stop_extreme"])
    stop = math.floor((extreme - TICK + 1e-9) / TICK) * TICK if sign == 1 else math.ceil((extreme + TICK - 1e-9) / TICK) * TICK
    risk_points = sign * (entry - stop)
    stop_fill = stop - sign * TICK
    risk_usd = abs(entry - stop_fill) * POINT_VALUE[product] + 5.0
    details = {"entry_time": entry_row.timestamp_utc.isoformat(), "entry_price": entry,
               "stop_price": stop, "initial_risk_usd": risk_usd}
    if risk_points <= 0:
        return None, "nonpositive_price_risk", details
    if risk_usd > 500.0:
        return None, "max_initial_risk", details
    raw_target = entry + sign * 2.0 * risk_points
    target = math.floor((raw_target + 1e-9) / TICK) * TICK if sign == 1 else math.ceil((raw_target - 1e-9) / TICK) * TICK
    exit_price = exit_stamp = exit_reason = None
    for row in after.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price, exit_stamp, exit_reason = float(row.open) - sign * TICK, row.timestamp_utc, "session_exit"
            break
        if sign == 1:
            if float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - TICK, "gap_stop"
            elif float(row.low) <= stop:
                exit_price, exit_reason = stop - TICK, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target - TICK, "target"
        else:
            if float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + TICK, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + TICK, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target + TICK, "target"
        if exit_price is not None:
            exit_stamp = row.timestamp_utc
            break
    if exit_price is None:
        return None, "exit_data_unavailable", details
    gross = sign * (float(exit_price) - entry) * POINT_VALUE[product]
    net = gross - 5.0
    return ReferenceTrade(candidate, product, contract, day, split, direction,
                          signal_time.tz_convert("UTC").isoformat(), entry_row.timestamp_utc.isoformat(),
                          entry, stop, target, exit_stamp.isoformat(), float(exit_price), str(exit_reason),
                          risk_usd, gross, net, net / risk_usd)


def _scan(candidate: str, product: str) -> tuple[list[ReferenceTrade], list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    raw, sessions, splits, roll_days = _visible_context(product)
    history: list[dict[str, Any]] = []
    trades: list[ReferenceTrade] = []
    signal_events: list[dict[str, Any]] = []
    session_events: list[dict[str, Any]] = []
    funnel = {key: 0 for key in ("visible_admitted_sessions", "purged_sessions", "roll_exclusions",
                                  "eligible_sessions", "sessions_with_signal", "raw_signals",
                                  "duplicate_signals", "orders_generated", "risk_rejections",
                                  "fills", "trades_closed", "account_blocked_signals")}
    equity = peak = 0.0
    account_breached = False
    for day in sessions:
        minutes = raw[raw.session_end_date.astype(str) == day].sort_values("timestamp_utc")
        if minutes.empty:
            continue
        funnel["visible_admitted_sessions"] += 1
        bars = _bars5(minutes)
        contract = str(minutes.selected_contract.iloc[0])
        summary = {"contract": contract, "high": float(minutes.high.max()), "low": float(minutes.low.min()),
                   "slots": {stamp.strftime("%H:%M"): float(row.volume) for stamp, row in bars.iterrows()}}
        base = {"candidate_id": candidate, "product": product, "session_end_date": day, "contract": contract}
        if day in roll_days:
            funnel["roll_exclusions"] += 1
            session_events.append({**base, "status": "excluded", "first_failing_condition": "roll_session"})
            continue
        if day not in splits:
            funnel["purged_sessions"] += 1
            session_events.append({**base, "status": "excluded", "first_failing_condition": "partition_purge"})
            history.append(summary)
            continue
        funnel["eligible_sessions"] += 1
        signals, reason = _all_signals(candidate, bars, history, contract)
        funnel["raw_signals"] += len(signals)
        if not signals:
            session_events.append({**base, "split": splits[day], "status": "no_signal", "first_failing_condition": reason})
            history.append(summary)
            continue
        funnel["sessions_with_signal"] += 1
        for rank, signal in enumerate(signals, 1):
            signal_events.append({**base, "split": splits[day], "signal_rank": rank,
                                  "direction": signal["direction"],
                                  "origin_time": signal["origin_time"].tz_convert("UTC").isoformat(),
                                  "signal_time": signal["signal_time"].tz_convert("UTC").isoformat(),
                                  "volume_ratio": signal["volume_ratio"], "baseline_count": signal["baseline_count"],
                                  "disposition": "primary" if rank == 1 else "duplicate_prevented"})
        if len(signals) > 1:
            funnel["duplicate_signals"] += len(signals) - 1
        if account_breached:
            funnel["account_blocked_signals"] += 1
            session_events.append({**base, "split": splits[day], "status": "rejected",
                                   "first_failing_condition": "trailing_drawdown_account_closed",
                                   "raw_signal_count": len(signals)})
            history.append(summary)
            continue
        execution = _reference_execute(candidate, product, contract, day, splits[day], minutes, signals[0])
        if isinstance(execution, tuple):
            _, rejection, details = execution
            funnel["risk_rejections"] += 1
            session_events.append({**base, "split": splits[day], "status": "rejected",
                                   "first_failing_condition": rejection, "raw_signal_count": len(signals), **details})
        else:
            funnel["orders_generated"] += 1
            funnel["fills"] += 1
            funnel["trades_closed"] += 1
            trades.append(execution)
            equity += execution.net_pnl_usd
            peak = max(peak, equity)
            account_breached = peak - equity > 2000.0
            session_events.append({**base, "split": splits[day], "status": "trade_closed",
                                   "first_failing_condition": None, "raw_signal_count": len(signals),
                                   "signal_time": execution.signal_time, "entry_time": execution.entry_time,
                                   "exit_time": execution.exit_time})
        history.append(summary)
    return trades, signal_events, session_events, funnel


def _compare(reference: list[ReferenceTrade], production: pd.DataFrame) -> dict[str, Any]:
    keys = ["candidate_id", "product", "session_end_date", "direction", "signal_time"]
    ref = pd.DataFrame([asdict(row) for row in reference])
    prod = production.copy()
    for frame in (ref, prod):
        if not frame.empty:
            for column in ("signal_time", "entry_time", "exit_time"):
                frame[column] = pd.to_datetime(frame[column], utc=True).map(lambda value: value.isoformat())
    ref_keys = {tuple(row[column] for column in keys): row for _, row in ref.iterrows()}
    prod_keys = {tuple(row[column] for column in keys): row for _, row in prod.iterrows()}
    false_negatives = [dict(zip(keys, key)) for key in sorted(ref_keys.keys() - prod_keys.keys())]
    false_positives = [dict(zip(keys, key)) for key in sorted(prod_keys.keys() - ref_keys.keys())]
    field_mismatches = []
    compare_fields = ["entry_time", "entry_price", "stop_price", "target_price", "exit_time",
                      "exit_price", "exit_reason", "initial_risk_usd", "gross_pnl_usd", "net_pnl_usd", "net_r"]
    for key in sorted(ref_keys.keys() & prod_keys.keys()):
        left, right = ref_keys[key], prod_keys[key]
        for field in compare_fields:
            a, b = left[field], right[field]
            equal = str(a) == str(b) if field.endswith("time") or field == "exit_reason" else abs(float(a) - float(b)) < 1e-8
            if not equal:
                field_mismatches.append({**dict(zip(keys, key)), "field": field,
                                         "reference": str(a), "production": str(b)})
    return {"reference_trades": len(ref), "production_trades": len(prod),
            "false_negatives": false_negatives, "false_positives": false_positives,
            "field_mismatches": field_mismatches,
            "exact_match": not false_negatives and not false_positives and not field_mismatches}


def run_exhaustive_signal_audit() -> dict[str, Any]:
    specs = build_futures_candidate_specs()
    production = pd.read_csv(PRODUCTION_LEDGER)
    all_reference: list[ReferenceTrade] = []
    signals: list[dict[str, Any]] = []
    sessions: list[dict[str, Any]] = []
    results: dict[str, Any] = {}
    for spec in specs:
        candidate = spec["candidate_id"]
        results[candidate] = {}
        for product in ("ES", "NQ"):
            trades, signal_rows, session_rows, funnel = _scan(candidate, product)
            all_reference.extend(trades)
            signals.extend(signal_rows)
            sessions.extend(session_rows)
            selected = production[(production["candidate_id"] == candidate) & (production["product"] == product)]
            results[candidate][product] = {"funnel": funnel, "comparison": _compare(trades, selected)}
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    reference_path = REPORT_ROOT / "futures_exhaustive_reference_trades.csv"
    signal_path = REPORT_ROOT / "futures_exhaustive_signals.csv"
    session_path = REPORT_ROOT / "futures_exhaustive_session_decisions.csv"
    pd.DataFrame([asdict(row) for row in all_reference]).to_csv(reference_path, index=False)
    pd.DataFrame(signals).to_csv(signal_path, index=False)
    pd.DataFrame(sessions).to_csv(session_path, index=False)
    exact = all(row[product]["comparison"]["exact_match"] for row in results.values() for product in ("ES", "NQ"))
    payload = {
        "schema_version": "futures_exhaustive_signal_audit_v1",
        "scope": "development_and_validation_only",
        "holdout_status": "SEALED_NOT_EVALUATED",
        "independent_implementation": True,
        "all_trade_ledgers_exact": exact,
        "results": results,
        "artifacts": {"reference_trades": str(reference_path.relative_to(ROOT)),
                      "signals": str(signal_path.relative_to(ROOT)),
                      "session_decisions": str(session_path.relative_to(ROOT))},
        "broker_execution_enabled": False,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    payload["audit_sha256"] = digest
    output = REPORT_ROOT / "futures_exhaustive_signal_audit.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_exhaustive_signal_audit(), indent=2))
