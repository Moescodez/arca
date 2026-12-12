"""Frozen ES/NQ ORB+FVG baseline replay over the admitted Massive dataset."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.orb_fvg_spec import build_orb_fvg_spec


INSTRUMENTS = {
    "ES": {"tick": 0.25, "point_value": 50.0},
    "NQ": {"tick": 0.25, "point_value": 20.0},
}
COMMISSION = 5.0
MAX_RISK = 500.0
EXECUTION_MODEL_VERSION = "futures_orb_execution_v2_conservative_fill_bar"


@dataclass
class FuturesTrade:
    product: str
    contract: str
    session_end_date: str
    direction: str
    regime: str
    signal_time: str
    entry_time: str
    entry_price: float
    stop_price: float
    target_price: float
    exit_time: str
    exit_price: float
    exit_reason: str
    initial_risk_usd: float
    pnl_usd: float
    net_r: float
    opening_range_high: float
    opening_range_low: float
    opening_volume_ratio: float
    fvg_far_edge: float
    fvg_near_edge: float
    split: str = ""


def _tick_floor(value: float, tick: float) -> float:
    return math.floor((value + 1e-9) / tick) * tick


def _tick_ceil(value: float, tick: float) -> float:
    return math.ceil((value - 1e-9) / tick) * tick


def _load_product(product: str) -> tuple[pd.DataFrame, list[str]]:
    frame = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    frame["timestamp_utc"] = pd.to_datetime(frame.timestamp_utc, utc=True)
    frame["timestamp_et"] = frame.timestamp_utc.dt.tz_convert("America/New_York")
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    sessions = quality.loc[quality.admitted.astype(bool), "session_end_date"].astype(str).tolist()
    local_date = frame.timestamp_et.dt.date.astype(str)
    clock = frame.timestamp_et.dt.time
    frame = frame[
        frame.session_end_date.astype(str).isin(sessions)
        & (local_date == frame.session_end_date.astype(str))
        & (clock >= pd.Timestamp("09:30").time())
        & (clock < pd.Timestamp("16:00").time())
    ].copy()
    return frame, sessions


def _daily_context(frame: pd.DataFrame, sessions: list[str]) -> pd.DataFrame:
    daily = frame.groupby(frame.session_end_date.astype(str)).agg(
        high=("high", "max"), low=("low", "min"), close=("close", "last")
    ).reindex(sessions)
    daily["range_pct"] = (daily.high - daily.low) / daily.close
    return daily


def _regime(daily: pd.DataFrame, index: int) -> str:
    if index < 100:
        return "insufficient_history"
    prior = daily.iloc[:index]
    recent20 = prior.tail(20)
    range_baseline = prior.range_pct.tail(100).median()
    if recent20.range_pct.mean() > range_baseline:
        return "high_volatility"
    five_return = prior.close.iloc[-1] / prior.close.iloc[-5] - 1
    if prior.close.iloc[-1] > recent20.close.mean() and five_return > 0:
        return "bull"
    if prior.close.iloc[-1] < recent20.close.mean() and five_return < 0:
        return "bear"
    return "sideways"


def _aggregate_5m(session: pd.DataFrame) -> pd.DataFrame:
    indexed = session.set_index("timestamp_et")
    return indexed.resample("5min", origin="start_day").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum")
    ).dropna()


def _find_fvg(five: pd.DataFrame, direction: str, tick: float) -> Optional[dict[str, Any]]:
    # Include the 09:30 and 09:35 predecessor candles so a three-candle
    # pattern whose current candle ends at 09:45 is eligible.  Conversely,
    # 10:55-starting candles do not complete until 11:00 and are ineligible.
    rows = five.between_time("09:30", "10:50", inclusive="both")
    for i in range(2, len(rows)):
        current, two_back = rows.iloc[i], rows.iloc[i - 2]
        signal_time = rows.index[i] + pd.Timedelta(minutes=5)
        if not (pd.Timestamp("09:45").time() <= signal_time.time() <= pd.Timestamp("10:55").time()):
            continue
        if direction == "long" and float(current.low) - float(two_back.high) >= tick - 1e-9:
            return {"signal_time": signal_time, "far": float(two_back.high), "near": float(current.low)}
        if direction == "short" and float(two_back.low) - float(current.high) >= tick - 1e-9:
            return {"signal_time": signal_time, "far": float(two_back.low), "near": float(current.high)}
    return None


def _execute(
    session: pd.DataFrame, *, product: str, direction: str, fvg: dict[str, Any],
    or_high: float, or_low: float, volume_ratio: float, regime: str,
    diagnostics: Optional[dict[str, int]] = None,
    trace: Optional[dict[str, Any]] = None,
) -> Optional[FuturesTrade]:
    tick, point_value = INSTRUMENTS[product]["tick"], INSTRUMENTS[product]["point_value"]
    sign = 1 if direction == "long" else -1
    entry = fvg["near"] + sign * tick
    stop = _tick_floor(or_low, tick) if direction == "long" else _tick_ceil(or_high, tick)
    stop_fill = stop - sign * tick
    initial_risk = abs(entry - stop_fill) * point_value + COMMISSION
    if trace is not None:
        trace.update({"entry_price": entry, "stop_price": stop, "initial_risk_usd": initial_risk,
                      "entry_order_generated": False, "order_filled": False})
    # The frozen policy rejects the setup before an order exists when one
    # contract plus costs exceeds the funded-account risk limit.
    if initial_risk <= 0 or initial_risk > MAX_RISK:
        if diagnostics is not None: diagnostics["funded_risk_rejected"] += 1
        if trace is not None:
            trace.update({"status": "signal_rejected", "first_failing_condition": "funded_risk_limit",
                          "reason": f"initial_risk_usd={initial_risk:.2f} exceeds {MAX_RISK:.2f}"})
        return None
    if diagnostics is not None: diagnostics["entry_orders_generated"] += 1
    if trace is not None:
        trace["entry_order_generated"] = True
    later = session[(session.timestamp_et >= fvg["signal_time"]) &
                    (session.timestamp_et.dt.time < pd.Timestamp("11:00").time())]
    fill_row = None
    for row in later.itertuples():
        if direction == "long":
            if float(row.low) <= or_low or float(row.open) < fvg["far"]:
                if diagnostics is not None: diagnostics["pre_fill_invalidated"] += 1
                if trace is not None:
                    trace.update({"status": "order_canceled", "first_failing_condition": "pre_fill_invalidation",
                                  "reason": "opposite opening-range break or gap through FVG far edge"})
                return None
            if float(row.low) <= fvg["near"]:
                if diagnostics is not None: diagnostics["entry_limits_touched"] += 1
                fill_row = row
                break
        else:
            if float(row.high) >= or_high or float(row.open) > fvg["far"]:
                if diagnostics is not None: diagnostics["pre_fill_invalidated"] += 1
                if trace is not None:
                    trace.update({"status": "order_canceled", "first_failing_condition": "pre_fill_invalidation",
                                  "reason": "opposite opening-range break or gap through FVG far edge"})
                return None
            if float(row.high) >= fvg["near"]:
                if diagnostics is not None: diagnostics["entry_limits_touched"] += 1
                fill_row = row
                break
    if fill_row is None:
        if diagnostics is not None: diagnostics["no_limit_fill"] += 1
        if trace is not None:
            trace.update({"status": "order_unfilled", "first_failing_condition": "entry_limit_not_touched",
                          "reason": "limit expired at 11:00 ET without a qualifying touch"})
        return None
    if diagnostics is not None: diagnostics["limit_filled"] += 1
    if trace is not None:
        trace.update({"order_filled": True, "fill_time": fill_row.timestamp_utc.isoformat()})
    target_raw = entry + sign * 2 * abs(entry - stop_fill)
    target = _tick_floor(target_raw, tick) if direction == "long" else _tick_ceil(target_raw, tick)
    after = session[session.timestamp_et >= fill_row.timestamp_et]
    exit_price = exit_time = exit_reason = None
    for row in after.itertuples():
        is_fill_bar = row.timestamp_et == fill_row.timestamp_et
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price = float(row.open) - sign * tick
            exit_time, exit_reason = row.timestamp_utc, "time_exit"
            break
        if direction == "long":
            # On the limit-fill minute the open and any earlier high happened
            # before the fill.  A stop below a long limit is necessarily
            # reachable only after price crossed the entry, but a target above
            # it may have occurred before the fill.  Process the certain stop;
            # defer an ambiguous favorable exit to the next observed minute.
            if is_fill_bar and float(row.low) <= stop:
                exit_price, exit_reason = stop - tick, "stop"
            elif is_fill_bar and float(row.high) >= target:
                if diagnostics is not None:
                    diagnostics["ambiguous_fill_bar_targets_deferred"] = diagnostics.get("ambiguous_fill_bar_targets_deferred", 0) + 1
                if trace is not None:
                    trace["fill_bar_target_deferred"] = True
                continue
            elif float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - tick, "gap_stop"
            elif float(row.low) <= stop:
                exit_price, exit_reason = stop - tick, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target - tick, "target"
        else:
            if is_fill_bar and float(row.high) >= stop:
                exit_price, exit_reason = stop + tick, "stop"
            elif is_fill_bar and float(row.low) <= target:
                if diagnostics is not None:
                    diagnostics["ambiguous_fill_bar_targets_deferred"] = diagnostics.get("ambiguous_fill_bar_targets_deferred", 0) + 1
                if trace is not None:
                    trace["fill_bar_target_deferred"] = True
                continue
            elif float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + tick, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + tick, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target + tick, "target"
        if exit_price is not None:
            exit_time = row.timestamp_utc
            break
    if exit_price is None:
        if diagnostics is not None: diagnostics["missing_exit_price"] += 1
        if trace is not None:
            trace.update({"status": "execution_error", "first_failing_condition": "missing_exit_price",
                          "reason": "no stop, target, or 15:55 liquidation price was available"})
        return None
    pnl = sign * (float(exit_price) - entry) * point_value - COMMISSION
    if diagnostics is not None: diagnostics["trades_created"] += 1
    if trace is not None:
        trace.update({"status": "trade_closed", "first_failing_condition": None,
                      "reason": exit_reason, "trade_closed": True})
    return FuturesTrade(
        product=product, contract=str(fill_row.selected_contract),
        session_end_date=str(fill_row.session_end_date), direction=direction,
        regime=regime, signal_time=fvg["signal_time"].tz_convert("UTC").isoformat(),
        entry_time=fill_row.timestamp_utc.isoformat(), entry_price=entry,
        stop_price=stop, target_price=target, exit_time=exit_time.isoformat(),
        exit_price=float(exit_price), exit_reason=str(exit_reason),
        initial_risk_usd=initial_risk, pnl_usd=pnl, net_r=pnl / initial_risk,
        opening_range_high=or_high, opening_range_low=or_low,
        opening_volume_ratio=volume_ratio, fvg_far_edge=fvg["far"], fvg_near_edge=fvg["near"],
    )


def run_product(
    product: str, *, collect_session_diagnostics: bool = False
) -> tuple[list[FuturesTrade], list[str], Dict[str, int]] | tuple[list[FuturesTrade], list[str], Dict[str, int], list[dict[str, Any]]]:
    frame, sessions = _load_product(product)
    daily = _daily_context(frame, sessions)
    trades: list[FuturesTrade] = []
    opening_volumes: list[float] = []
    diagnostics = {key: 0 for key in (
        "sessions", "complete_opening_ranges", "htf_history_available", "valid_volume_baselines",
        "volume_confirmed", "opening_bias_confirmed", "opening_range_breakouts",
        "higher_timeframe_confirmed", "fvg_confirmed", "pre_fill_invalidated",
        "entry_orders_generated", "entry_limits_touched", "no_limit_fill", "limit_filled",
        "funded_risk_rejected", "missing_exit_price",
        "ambiguous_fill_bar_targets_deferred",
        "trades_created",
    )}
    session_diagnostics: list[dict[str, Any]] = []
    for index, session_name in enumerate(sessions):
        diagnostics["sessions"] += 1
        session = frame[frame.session_end_date.astype(str) == session_name].sort_values("timestamp_utc")
        trace: dict[str, Any] = {
            "product": product, "session_end_date": session_name,
            "contract": str(session.selected_contract.iloc[0]) if len(session) else None,
            "status": "no_signal", "first_failing_condition": None, "reason": None,
            "valid_opening_range": False, "htf_history_available": index >= 5,
            "valid_volume_baseline": False, "directional_bias": None,
            "opening_range_breakout": False, "opening_range_breakout_is_gate": False,
            "htf_confirmed": False, "fvg_confirmed": False,
            "entry_order_generated": False, "entry_limit_touched": False,
            "order_filled": False, "trade_closed": False,
        }
        if index >= 5:
            diagnostics["htf_history_available"] += 1
        opening = session[(session.timestamp_et.dt.time >= pd.Timestamp("09:30").time()) &
                          (session.timestamp_et.dt.time < pd.Timestamp("09:45").time())]
        if len(opening) != 15:
            opening_volumes.append(float(opening.volume.sum()))
            trace.update({"status": "data_unavailable", "first_failing_condition": "opening_range",
                          "reason": f"expected 15 opening bars; found {len(opening)}"})
            session_diagnostics.append(trace)
            continue
        diagnostics["complete_opening_ranges"] += 1
        trace["valid_opening_range"] = True
        opening_volume = float(opening.volume.sum())
        if index < 20 or len(opening_volumes) < 20:
            opening_volumes.append(opening_volume)
            trace.update({"status": "data_unavailable", "first_failing_condition": "volume_warmup",
                          "reason": "fewer than 20 prior admitted opening ranges"})
            session_diagnostics.append(trace)
            continue
        baseline = float(np.median(opening_volumes[-20:]))
        if not math.isfinite(baseline) or baseline <= 0:
            opening_volumes.append(opening_volume)
            trace.update({"status": "data_unavailable", "first_failing_condition": "volume_baseline",
                          "reason": "prior-20 median opening volume is unavailable or nonpositive"})
            session_diagnostics.append(trace)
            continue
        diagnostics["valid_volume_baselines"] += 1
        trace["valid_volume_baseline"] = True
        volume_ratio = opening_volume / baseline if baseline > 0 else 0.0
        trace["opening_volume_ratio"] = volume_ratio
        opening_volumes.append(opening_volume)
        if volume_ratio < 1.30 or index < 5:
            trace.update({"first_failing_condition": "volume_confirmation",
                          "reason": f"opening volume ratio {volume_ratio:.6f} is below 1.30"})
            session_diagnostics.append(trace)
            continue
        diagnostics["volume_confirmed"] += 1
        or_high, or_low = float(opening.high.max()), float(opening.low.min())
        width = or_high - or_low
        if width <= 0:
            continue
        first_open, final_close = float(opening.open.iloc[0]), float(opening.close.iloc[-1])
        close_position = (final_close - or_low) / width
        if close_position >= .75 and final_close > first_open:
            direction = "long"
        elif close_position <= .25 and final_close < first_open:
            direction = "short"
        else:
            trace.update({"first_failing_condition": "directional_bias",
                          "reason": "opening-range close did not establish frozen top/bottom-quartile bias"})
            session_diagnostics.append(trace)
            continue
        diagnostics["opening_bias_confirmed"] += 1
        trace["directional_bias"] = direction
        post_opening = session[(session.timestamp_et.dt.time >= pd.Timestamp("09:45").time()) &
                               (session.timestamp_et.dt.time < pd.Timestamp("11:00").time())]
        breakout = bool((post_opening.high > or_high).any()) if direction == "long" else bool((post_opening.low < or_low).any())
        trace["opening_range_breakout"] = breakout
        if breakout:
            diagnostics["opening_range_breakouts"] += 1
        prior5 = daily.iloc[index - 5:index]
        if direction == "long":
            htf = prior5.high.is_monotonic_increasing and prior5.low.is_monotonic_increasing
        else:
            htf = prior5.high.is_monotonic_decreasing and prior5.low.is_monotonic_decreasing
        if not htf:
            trace.update({"first_failing_condition": "higher_timeframe_confirmation",
                          "reason": "prior five admitted RTH highs/lows were not monotonic in signal direction"})
            session_diagnostics.append(trace)
            continue
        diagnostics["higher_timeframe_confirmed"] += 1
        trace["htf_confirmed"] = True
        fvg = _find_fvg(_aggregate_5m(session), direction, INSTRUMENTS[product]["tick"])
        if not fvg:
            trace.update({"first_failing_condition": "fair_value_gap",
                          "reason": "no directional three-candle 5-minute FVG confirmed by 10:55 ET"})
            session_diagnostics.append(trace)
            continue
        diagnostics["fvg_confirmed"] += 1
        trace.update({"fvg_confirmed": True, "fvg_signal_time": fvg["signal_time"].isoformat()})
        trade = _execute(session, product=product, direction=direction, fvg=fvg,
                         or_high=or_high, or_low=or_low, volume_ratio=volume_ratio,
                         regime=_regime(daily, index), diagnostics=diagnostics, trace=trace)
        trace["entry_limit_touched"] = bool(trace.get("order_filled"))
        if trade:
            trades.append(trade)
        session_diagnostics.append(trace)
    if collect_session_diagnostics:
        return trades, sessions, diagnostics, session_diagnostics
    return trades, sessions, diagnostics


def _metrics(trades: list[FuturesTrade]) -> Dict[str, Any]:
    if not trades:
        return {"sample_size": 0, "win_rate": None, "expectancy_r": None,
                "profit_factor": None, "max_drawdown_usd": None, "net_pnl_usd": 0.0}
    pnl = np.array([trade.pnl_usd for trade in trades], dtype=float)
    rr = np.array([trade.net_r for trade in trades], dtype=float)
    equity = np.r_[0.0, np.cumsum(pnl)]
    drawdown = equity - np.maximum.accumulate(equity)
    loss = abs(float(pnl[pnl < 0].sum()))
    return {
        "sample_size": len(trades),
        "win_rate": round(float((pnl > 0).mean()), 4),
        "expectancy_r": round(float(rr.mean()), 4),
        "profit_factor": round(float(pnl[pnl > 0].sum()) / loss, 4) if loss else None,
        "max_drawdown_usd": round(abs(float(drawdown.min())), 2),
        "net_pnl_usd": round(float(pnl.sum()), 2),
        "average_win_r": round(float(rr[rr > 0].mean()), 4) if (rr > 0).any() else None,
        "average_loss_r": round(float(rr[rr < 0].mean()), 4) if (rr < 0).any() else None,
    }


def _assign_splits(trades: list[FuturesTrade], sessions: list[str]) -> Dict[str, list[FuturesTrade]]:
    n = len(sessions)
    first, second = int(n * .50), int(n * .75)
    development = set(sessions[:first])
    validation = set(sessions[first + 1:second])
    holdout = set(sessions[second + 1:])
    groups = {"development": [], "validation": [], "holdout": []}
    for trade in trades:
        if trade.session_end_date in development:
            trade.split = "development"
        elif trade.session_end_date in validation:
            trade.split = "validation"
        elif trade.session_end_date in holdout:
            trade.split = "holdout"
        else:
            trade.split = "purged"
        if trade.split in groups:
            groups[trade.split].append(trade)
    return groups


def _bootstrap_ci(trades: list[FuturesTrade]) -> Optional[list[float]]:
    if len(trades) < 5:
        return None
    rr = np.array([trade.net_r for trade in trades])
    block = max(2, int(math.sqrt(len(rr))))
    rng = np.random.default_rng(42)
    draws = []
    for _ in range(2000):
        starts = rng.integers(0, len(rr), math.ceil(len(rr) / block))
        indices = np.concatenate([(start + np.arange(block)) % len(rr) for start in starts])[:len(rr)]
        draws.append(float(rr[indices].mean()))
    return [round(float(value), 4) for value in np.percentile(draws, [2.5, 97.5])]


def _independent_recalculation(trades: list[FuturesTrade]) -> Dict[str, Any]:
    """Independent arithmetic replay; signal generation still has one implementation."""
    recalculated = []
    for trade in trades:
        point_value = INSTRUMENTS[trade.product]["point_value"]
        sign = 1 if trade.direction == "long" else -1
        pnl = sign * (trade.exit_price - trade.entry_price) * point_value - COMMISSION
        recalculated.append((round(pnl, 8), round(pnl / trade.initial_risk_usd, 8)))
    exact = all(
        abs(pnl - trade.pnl_usd) < 1e-7 and abs(rr - trade.net_r) < 1e-7
        for trade, (pnl, rr) in zip(trades, recalculated)
    )
    payload = json.dumps(recalculated, separators=(",", ":")).encode()
    return {
        "arithmetic_exact_match": exact,
        "trade_count": len(trades),
        "recalculated_ledger_sha256": hashlib.sha256(payload).hexdigest(),
        "independent_signal_generation": False,
        "qualification_blocker": "A second independent signal-generation implementation is still required.",
    }


def run_baseline() -> Dict[str, Any]:
    spec = build_orb_fvg_spec()
    all_trades, results = [], {}
    for product in ("ES", "NQ"):
        trades, sessions, diagnostics = run_product(product)
        groups = _assign_splits(trades, sessions)
        for trade in trades:
            all_trades.append(trade)
        result = {
            "sessions": len(sessions),
            "gate_diagnostics": diagnostics,
            "overall": _metrics(trades),
            "windows": {name: {**_metrics(rows), "expectancy_ci95": _bootstrap_ci(rows)} for name, rows in groups.items()},
            "by_regime": {
                regime: _metrics([trade for trade in trades if trade.regime == regime])
                for regime in sorted({trade.regime for trade in trades})
            },
        }
        holdout = result["windows"]["holdout"]
        result["qualification_checks"] = {
            "minimum_total_trades": result["overall"]["sample_size"] >= 100,
            "minimum_holdout_trades": holdout["sample_size"] >= 30,
            "positive_validation_expectancy": (result["windows"]["validation"]["expectancy_r"] or 0) > 0,
            "positive_holdout_expectancy": (holdout["expectancy_r"] or 0) > 0,
            "holdout_profit_factor_1_2": (holdout["profit_factor"] or 0) >= 1.2,
            "holdout_ci_above_zero": bool(holdout["expectancy_ci95"] and holdout["expectancy_ci95"][0] > 0),
        }
        result["qualified"] = all(result["qualification_checks"].values())
        results[product] = result
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    ledger_path = REPORT_ROOT / "orb_fvg_baseline_trades.csv"
    pd.DataFrame([asdict(trade) for trade in all_trades]).to_csv(ledger_path, index=False)
    verification = _independent_recalculation(all_trades)
    payload = {
        "schema_version": "futures_orb_fvg_baseline_v2",
        "execution_model_version": EXECUTION_MODEL_VERSION,
        "spec_sha256": spec["spec_sha256"],
        "parameters_optimized": False,
        "data_admission": "ADMITTED_WITH_EXCLUSIONS",
        "results": results,
        "independent_verification": verification,
        "strategy_qualified": any(row["qualified"] for row in results.values()) and verification["independent_signal_generation"],
        "broker_execution_enabled": False,
        "trade_ledger": str(ledger_path.relative_to(ROOT)),
    }
    report_path = REPORT_ROOT / "orb_fvg_baseline_report.json"
    report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(report_path.relative_to(ROOT))
    return payload
