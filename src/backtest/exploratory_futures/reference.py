"""Independent development scanner for next-generation futures hypotheses.

No signal or execution helper is imported from the exploratory production
engine. This is intentionally repetitive so correlated implementation errors
are easier to detect.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.exploratory_futures.specs import build_exploratory_specs


OUT = REPORT_ROOT / "exploratory_next_generation"
TICK = .25
POINT = {"ES": 50.0, "NQ": 20.0}


def _source(product: str) -> tuple[pd.DataFrame, list[str], set[str]]:
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    all_days = quality.loc[quality.admitted.astype(bool), "session_end_date"].astype(str).tolist()
    days = all_days[: int(len(all_days) * .5)]
    roll = pd.read_csv(NORMALIZED_ROOT / f"{product}_roll_calendar.csv")
    roll_days = set(roll.loc[roll.rolled.astype(bool), "session_end_date"].astype(str))
    rows = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    rows = rows[rows.session_end_date.astype(str).isin(set(days))].copy()
    rows["timestamp_utc"] = pd.to_datetime(rows.timestamp_utc, utc=True)
    rows["timestamp_et"] = rows.timestamp_utc.dt.tz_convert("America/New_York")
    clock = rows.timestamp_et.dt.time
    rows = rows[(rows.timestamp_et.dt.date.astype(str) == rows.session_end_date.astype(str)) &
                (clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())]
    return rows, days, roll_days


def _aggregate(minutes: pd.DataFrame) -> pd.DataFrame:
    rows = minutes.copy()
    rows["weighted"] = ((rows.high + rows.low + rows.close) / 3) * rows.volume
    output = rows.set_index("timestamp_et").groupby(pd.Grouper(freq="5min", origin="start_day")).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
        volume=("volume", "sum"), weighted=("weighted", "sum"),
    ).dropna()
    output["completed"] = output.index + pd.Timedelta(minutes=5)
    output["vwap_ref"] = output.weighted.cumsum() / output.volume.cumsum()
    return output


def _day_record(minutes: pd.DataFrame, bars: pd.DataFrame) -> dict[str, Any]:
    return {"contract": str(minutes.selected_contract.iloc[0]), "high": float(minutes.high.max()),
            "low": float(minutes.low.min()), "close": float(minutes.close.iloc[-1]),
            "range": float(minutes.high.max() - minutes.low.min()),
            "volumes": {index.strftime("%H:%M"): float(row.volume) for index, row in bars.iterrows()}}


def _reference_signal(candidate: str, bars: pd.DataFrame, prior: list[dict[str, Any]], contract: str) -> dict[str, Any] | None:
    opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                   (bars.index.time < pd.Timestamp("10:00").time())]
    if candidate == "explore-prior-session-liquidity-sweep-v1":
        if not prior or prior[-1]["contract"] != contract:
            return None
        ref = prior[-1]
        candidates = bars[(bars.completed.dt.time >= pd.Timestamp("09:40").time()) &
                          (bars.completed.dt.time <= pd.Timestamp("11:30").time())]
        for _, row in candidates.iterrows():
            buy = row.low <= ref["low"] - TICK and row.close >= ref["low"] + TICK
            sell = row.high >= ref["high"] + TICK and row.close <= ref["high"] - TICK
            if bool(buy) != bool(sell):
                return {"direction": "long" if buy else "short", "time": row.completed,
                        "extreme": float(row.low if buy else row.high), "target": None}
        return None
    if len(opening) != 6:
        return None
    if candidate == "explore-opening-range-continuation-v1":
        top, bottom = float(opening.high.max()), float(opening.low.min())
        candidates = bars[(bars.completed.dt.time >= pd.Timestamp("10:05").time()) &
                          (bars.completed.dt.time <= pd.Timestamp("11:30").time())]
        for stamp, row in candidates.iterrows():
            buy, sell = row.close >= top + TICK, row.close <= bottom - TICK
            if bool(buy) == bool(sell):
                continue
            historical = [day["volumes"].get(stamp.strftime("%H:%M")) for day in prior if day["contract"] == contract]
            historical = [float(value) for value in historical if value is not None]
            if len(historical) >= 20 and row.volume >= float(np.median(historical[-20:])):
                return {"direction": "long" if buy else "short", "time": row.completed,
                        "extreme": float(row.low if buy else row.high), "target": None}
        return None
    width = float(opening.high.max() - opening.low.min())
    if width <= 0:
        return None
    candidates = bars[(bars.completed.dt.time >= pd.Timestamp("10:05").time()) &
                      (bars.completed.dt.time <= pd.Timestamp("12:00").time())]
    for _, row in candidates.iterrows():
        buy = row.low <= row.vwap_ref - .5 * width and row.close > row.open
        sell = row.high >= row.vwap_ref + .5 * width and row.close < row.open
        if bool(buy) != bool(sell):
            target = math.floor(row.vwap_ref / TICK) * TICK if buy else math.ceil(row.vwap_ref / TICK) * TICK
            return {"direction": "long" if buy else "short", "time": row.completed,
                    "extreme": float(row.low if buy else row.high), "target": float(target)}
    return None


def _reference_trade(spec: dict[str, Any], product: str, minutes: pd.DataFrame, signal: dict[str, Any]) -> dict[str, Any] | None:
    side = 1 if signal["direction"] == "long" else -1
    future = minutes[minutes.timestamp_et >= signal["time"]]
    if future.empty:
        return None
    entry_bar = future.iloc[0]
    entry = float(entry_bar.open) + side * TICK
    stop = (math.floor((signal["extreme"] - TICK + 1e-9) / TICK) * TICK if side == 1
            else math.ceil((signal["extreme"] + TICK - 1e-9) / TICK) * TICK)
    price_risk = side * (entry - stop)
    risk = abs(entry - (stop - side * TICK)) * POINT[product] + 5.0
    if price_risk <= 0 or risk > 500:
        return None
    if signal["target"] is None:
        raw_target = entry + side * 2 * price_risk
        target = math.floor((raw_target + 1e-9) / TICK) * TICK if side == 1 else math.ceil((raw_target - 1e-9) / TICK) * TICK
    else:
        target = signal["target"]
        if side * (target - entry) <= 0:
            return None
    exit_price = exit_stamp = exit_kind = None
    for row in future.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price, exit_stamp, exit_kind = float(row.open) - side * TICK, row.timestamp_utc, "session_exit"
            break
        if side == 1:
            if row.open <= stop:
                exit_price, exit_kind = float(row.open) - TICK, "gap_stop"
            elif row.low <= stop:
                exit_price, exit_kind = stop - TICK, "stop"
            elif row.high >= target:
                exit_price, exit_kind = target - TICK, "target"
        else:
            if row.open >= stop:
                exit_price, exit_kind = float(row.open) + TICK, "gap_stop"
            elif row.high >= stop:
                exit_price, exit_kind = stop + TICK, "stop"
            elif row.low <= target:
                exit_price, exit_kind = target + TICK, "target"
        if exit_price is not None:
            exit_stamp = row.timestamp_utc
            break
    if exit_price is None:
        return None
    net = side * (exit_price - entry) * POINT[product] - 5.0
    return {"candidate_id": spec["candidate_id"], "spec_sha256": spec["spec_sha256"],
            "product": product, "contract": str(entry_bar.selected_contract),
            "session_end_date": str(entry_bar.session_end_date), "direction": signal["direction"],
            "signal_time": signal["time"].tz_convert("UTC").isoformat(),
            "entry_time": entry_bar.timestamp_utc.isoformat(), "entry_price": entry,
            "stop_price": stop, "target_price": target, "exit_time": exit_stamp.isoformat(),
            "exit_price": exit_price, "exit_reason": exit_kind, "initial_risk_usd": risk,
            "net_pnl_usd": net, "net_r": net / risk}


def _scan(spec: dict[str, Any], product: str) -> list[dict[str, Any]]:
    raw, days, rolls = _source(product)
    history = []
    trades = []
    equity = peak = 0.0
    closed = False
    for day in days:
        minutes = raw[raw.session_end_date.astype(str) == day].sort_values("timestamp_utc")
        if minutes.empty:
            continue
        bars = _aggregate(minutes)
        record = _day_record(minutes, bars)
        if day in rolls:
            continue
        signal = _reference_signal(spec["candidate_id"], bars, history, record["contract"])
        if signal is not None and not closed:
            trade = _reference_trade(spec, product, minutes, signal)
            if trade is not None:
                trades.append(trade)
                equity += trade["net_pnl_usd"]
                peak = max(peak, equity)
                closed = peak - equity > 2000.0
        history.append(record)
    return trades


def _comparison(reference: pd.DataFrame, production: pd.DataFrame) -> dict[str, Any]:
    key = ["candidate_id", "product", "session_end_date", "direction", "signal_time"]
    for frame in (reference, production):
        for column in ("signal_time", "entry_time", "exit_time"):
            if not frame.empty:
                frame[column] = pd.to_datetime(frame[column], utc=True).map(lambda value: value.isoformat())
    left = {tuple(row[name] for name in key): row for _, row in reference.iterrows()}
    right = {tuple(row[name] for name in key): row for _, row in production.iterrows()}
    missing = [dict(zip(key, value)) for value in sorted(left.keys() - right.keys())]
    extra = [dict(zip(key, value)) for value in sorted(right.keys() - left.keys())]
    mismatches = []
    fields = ["entry_time", "entry_price", "stop_price", "target_price", "exit_time", "exit_price",
              "exit_reason", "initial_risk_usd", "net_pnl_usd", "net_r"]
    for value in sorted(left.keys() & right.keys()):
        for field in fields:
            a, b = left[value][field], right[value][field]
            same = str(a) == str(b) if field.endswith("time") or field == "exit_reason" else abs(float(a) - float(b)) < 1e-8
            if not same:
                mismatches.append({**dict(zip(key, value)), "field": field, "reference": str(a), "production": str(b)})
    return {"reference_trades": len(reference), "production_trades": len(production),
            "false_negatives": missing, "false_positives": extra,
            "field_mismatches": mismatches, "exact": not missing and not extra and not mismatches}


def run_reference_verification() -> dict[str, Any]:
    production = pd.read_csv(OUT / "development_trades.csv")
    reference_rows = []
    results = {}
    for spec in build_exploratory_specs():
        results[spec["candidate_id"]] = {}
        for product in ("ES", "NQ"):
            rows = _scan(spec, product)
            reference_rows.extend(rows)
            selected = production[(production["candidate_id"] == spec["candidate_id"]) &
                                  (production["product"] == product)].copy()
            results[spec["candidate_id"]][product] = _comparison(pd.DataFrame(rows), selected)
    reference_path = OUT / "reference_development_trades.csv"
    pd.DataFrame(reference_rows).to_csv(reference_path, index=False)
    exact = all(value[product]["exact"] for value in results.values() for product in ("ES", "NQ"))
    payload = {"schema_version": "exploratory_futures_reference_v1", "independent_implementation": True,
               "all_exact": exact, "results": results, "reference_ledger": str(reference_path.relative_to(ROOT)),
               "validation_status": "SEALED_NOT_EVALUATED", "holdout_status": "SEALED_NOT_EVALUATED",
               "broker_execution_enabled": False}
    output = OUT / "reference_verification.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_reference_verification(), indent=2))
