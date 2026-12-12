"""Deterministic development/validation replay for frozen ES/NQ candidates."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.futures_candidate_specs import build_futures_candidate_specs
from src.backtest.funded_account_compliance import ComplianceTracker, EquityRange, MODEL_VERSION
from src.backtest.orb_fvg_spec import build_orb_fvg_spec


EXPECTED_ORB_HASH = "c13673396cfa43a4178388dff6d847c9963d37c6fc24ee40bf0784ecd1aacf2a"
EXPECTED_CANDIDATE_HASHES = {
    "prior-session-polarity-retest-v1": "efd206b9e0562840b15b1276801b54be38adef0fd5cc3c439ecac82dba9f52df",
    "opening-range-contraction-volume-breakout-v1": "72d83abbccb30a01ca9bf6a413fe492ef399b6a12fdc5643091cbb69aa16016a",
    "prior-session-failed-breakout-v1": "f2b4e45fe17232b79930a522fee9edeab57dd3682d90f1deec20d7772ca5d946",
}
POINT_VALUE = {"ES": 50.0, "NQ": 20.0}
TICK = 0.25
EXECUTION_MODEL_VERSION = "futures_candidate_execution_v2_account_compliance"


@dataclass
class CandidateTrade:
    candidate_id: str
    spec_sha256: str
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
    slippage_ticks: int
    commission_usd: float
    initial_risk_usd: float
    gross_pnl_usd: float
    net_pnl_usd: float
    net_r: float


def _assert_frozen() -> list[dict[str, Any]]:
    if build_orb_fvg_spec()["spec_sha256"] != EXPECTED_ORB_HASH:
        raise RuntimeError("frozen ORB+FVG hash changed")
    specs = build_futures_candidate_specs()
    actual = {row["candidate_id"]: row["spec_sha256"] for row in specs}
    if actual != EXPECTED_CANDIDATE_HASHES:
        raise RuntimeError("frozen candidate specification hash changed")
    return specs


def _split_sessions(product: str) -> tuple[list[str], dict[str, str], set[str]]:
    quality = pd.read_csv(REPORT_ROOT / f"{product}_session_quality.csv")
    sessions = quality.loc[quality.admitted.astype(bool), "session_end_date"].astype(str).tolist()
    first, second = int(len(sessions) * .50), int(len(sessions) * .75)
    split = {session: "development" for session in sessions[:first]}
    split.update({session: "validation" for session in sessions[first + 1:second]})
    analyzed = sessions[:second]
    roll = pd.read_csv(NORMALIZED_ROOT / f"{product}_roll_calendar.csv")
    roll_sessions = set(roll.loc[roll.rolled.astype(bool), "session_end_date"].astype(str))
    return analyzed, split, roll_sessions


def _load_product(product: str) -> tuple[pd.DataFrame, list[str], dict[str, str], set[str]]:
    sessions, split, roll_sessions = _split_sessions(product)
    # The strategy path discards the sealed final 25% before any aggregation or signal calculation.
    frame = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
    frame = frame[frame.session_end_date.astype(str).isin(set(sessions))].copy()
    frame["timestamp_utc"] = pd.to_datetime(frame.timestamp_utc, utc=True)
    frame["timestamp_et"] = frame.timestamp_utc.dt.tz_convert("America/New_York")
    local_date = frame.timestamp_et.dt.date.astype(str)
    clock = frame.timestamp_et.dt.time
    frame = frame[(local_date == frame.session_end_date.astype(str)) &
                  (clock >= pd.Timestamp("09:30").time()) &
                  (clock < pd.Timestamp("16:00").time())].copy()
    return frame, sessions, split, roll_sessions


def _five_minutes(session: pd.DataFrame) -> pd.DataFrame:
    return session.set_index("timestamp_et").resample("5min", origin="start_day").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"),
    ).dropna().assign(end_time=lambda x: x.index + pd.Timedelta(minutes=5))


def _same_slot_ratio(history: list[dict[str, Any]], slot: str, volume: float, contract: str) -> float | None:
    values = [float(row["slots"][slot]) for row in history
              if row["contract"] == contract and slot in row["slots"]]
    if len(values) < 20:
        return None
    baseline = float(np.median(values[-20:]))
    return volume / baseline if baseline > 0 else None


def _execute(
    *, candidate_id: str, spec_hash: str, product: str, session: pd.DataFrame,
    split: str, direction: str, signal_time: pd.Timestamp, stop_extreme: float,
    slippage_ticks: int = 1, commission: float = 5.0,
) -> CandidateTrade | None:
    sign = 1 if direction == "long" else -1
    rows = session[session.timestamp_et >= signal_time]
    if rows.empty:
        return None
    entry_row = next(rows.itertuples())
    entry = float(entry_row.open) + sign * TICK * slippage_ticks
    stop = (math.floor((stop_extreme - TICK + 1e-9) / TICK) * TICK if direction == "long"
            else math.ceil((stop_extreme + TICK - 1e-9) / TICK) * TICK)
    risk_points = sign * (entry - stop)
    stop_fill = stop - sign * TICK * slippage_ticks
    initial_risk = abs(entry - stop_fill) * POINT_VALUE[product] + commission
    if risk_points <= 0 or initial_risk > 500.0:
        return None
    target_raw = entry + sign * 2.0 * risk_points
    target = (math.floor((target_raw + 1e-9) / TICK) * TICK if direction == "long"
              else math.ceil((target_raw - 1e-9) / TICK) * TICK)
    exit_price = exit_time = exit_reason = None
    for row in rows.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            exit_price, exit_time, exit_reason = float(row.open) - sign * TICK * slippage_ticks, row.timestamp_utc, "session_exit"
            break
        if direction == "long":
            if float(row.open) <= stop:
                exit_price, exit_reason = float(row.open) - TICK * slippage_ticks, "gap_stop"
            elif float(row.low) <= stop:  # conservative precedence when stop and target share a bar
                exit_price, exit_reason = stop - TICK * slippage_ticks, "stop"
            elif float(row.high) >= target:
                exit_price, exit_reason = target - TICK * slippage_ticks, "target"
        else:
            if float(row.open) >= stop:
                exit_price, exit_reason = float(row.open) + TICK * slippage_ticks, "gap_stop"
            elif float(row.high) >= stop:
                exit_price, exit_reason = stop + TICK * slippage_ticks, "stop"
            elif float(row.low) <= target:
                exit_price, exit_reason = target + TICK * slippage_ticks, "target"
        if exit_price is not None:
            exit_time = row.timestamp_utc
            break
    if exit_price is None:
        return None
    gross = sign * (float(exit_price) - entry) * POINT_VALUE[product]
    net = gross - commission
    return CandidateTrade(
        candidate_id, spec_hash, product, str(entry_row.selected_contract),
        str(entry_row.session_end_date), split, direction, signal_time.tz_convert("UTC").isoformat(),
        entry_row.timestamp_utc.isoformat(), entry, stop, target, exit_time.isoformat(),
        float(exit_price), str(exit_reason), slippage_ticks, commission, initial_risk,
        gross, net, net / initial_risk,
    )


def _signals_for_session(
    candidate_id: str, five: pd.DataFrame, history: list[dict[str, Any]], contract: str,
) -> Iterable[tuple[str, pd.Timestamp, float]]:
    if len(history) < 20:
        return []
    prior_same = next((row for row in reversed(history) if row["contract"] == contract), None)
    if candidate_id != "opening-range-contraction-volume-breakout-v1" and prior_same is None:
        return []
    signals: list[tuple[str, pd.Timestamp, float]] = []
    if candidate_id == "prior-session-polarity-retest-v1":
        reference = {"long": prior_same["high"], "short": prior_same["low"]}
        rows = five[(five.end_time.dt.time >= pd.Timestamp("09:50").time()) &
                    (five.end_time.dt.time <= pd.Timestamp("11:00").time())]
        for position, (stamp, row) in enumerate(rows.iterrows()):
            for direction in ("long", "short"):
                level = reference[direction]
                ratio = _same_slot_ratio(history, stamp.strftime("%H:%M"), float(row.volume), contract)
                broke = float(row.close) >= level + TICK if direction == "long" else float(row.close) <= level - TICK
                if not broke or ratio is None or ratio < 1.30:
                    continue
                for _, retest in rows.iloc[position + 1:position + 7].iterrows():
                    valid = (float(retest.low) <= level and float(retest.close) >= level) if direction == "long" else (float(retest.high) >= level and float(retest.close) <= level)
                    if valid and retest.end_time.time() <= pd.Timestamp("11:30").time():
                        signals.append((direction, retest.end_time, float(retest.low if direction == "long" else retest.high)))
                        return signals
                # An earlier qualifying breakout can fail its six-bar retest
                # while a later breakout in the same frozen window succeeds.
                # Continue the exhaustive causal scan; duplicate prevention is
                # still enforced by returning the first completed signal.
                continue
    elif candidate_id == "opening-range-contraction-volume-breakout-v1":
        opening = five[(five.index.time >= pd.Timestamp("09:30").time()) &
                       (five.index.time < pd.Timestamp("10:00").time())]
        if len(opening) != 6:
            return []
        high, low = float(opening.high.max()), float(opening.low.min())
        rows = five[(five.end_time.dt.time >= pd.Timestamp("10:05").time()) &
                    (five.end_time.dt.time <= pd.Timestamp("11:30").time())]
        for stamp, row in rows.iterrows():
            before = five[five.index < stamp].tail(4)
            if len(before) != 4:
                continue
            previous_close = before.close.shift(1)
            ranges = pd.concat([
                before.high - before.low,
                (before.high - previous_close).abs(),
                (before.low - previous_close).abs(),
            ], axis=1).max(axis=1).iloc[-3:].to_numpy(float)
            if not (ranges[0] > ranges[1] > ranges[2] and ranges[2] <= .60 * ranges[0]):
                continue
            ratio = _same_slot_ratio(history, stamp.strftime("%H:%M"), float(row.volume), contract)
            if ratio is None or ratio < 1.50:
                continue
            if float(row.close) >= high + TICK:
                signals.append(("long", row.end_time, float(row.low)))
                return signals
            if float(row.close) <= low - TICK:
                signals.append(("short", row.end_time, float(row.high)))
                return signals
    else:
        rows = five[(five.end_time.dt.time >= pd.Timestamp("09:50").time()) &
                    (five.end_time.dt.time <= pd.Timestamp("11:30").time())]
        for stamp, row in rows.iterrows():
            ratio = _same_slot_ratio(history, stamp.strftime("%H:%M"), float(row.volume), contract)
            if ratio is None or ratio < 1.30:
                continue
            failed_high = float(row.high) >= prior_same["high"] + TICK and float(row.close) <= prior_same["high"] - TICK
            failed_low = float(row.low) <= prior_same["low"] - TICK and float(row.close) >= prior_same["low"] + TICK
            if failed_high != failed_low:
                direction = "short" if failed_high else "long"
                signals.append((direction, row.end_time, float(row.high if failed_high else row.low)))
                return signals
    return signals


def _metrics(trades: list[CandidateTrade]) -> dict[str, Any]:
    if not trades:
        return {"trades": 0, "win_rate": None, "net_expectancy_r": None, "profit_factor": None,
                "max_drawdown_usd": None, "average_winner_r": None, "average_loser_r": None,
                "net_pnl_usd": 0.0}
    pnl = np.array([row.net_pnl_usd for row in trades])
    rr = np.array([row.net_r for row in trades])
    equity = np.r_[0.0, pnl.cumsum()]
    dd = equity - np.maximum.accumulate(equity)
    losses = abs(float(pnl[pnl < 0].sum()))
    return {"trades": len(trades), "win_rate": round(float((pnl > 0).mean()), 4),
            "net_expectancy_r": round(float(rr.mean()), 4),
            "profit_factor": round(float(pnl[pnl > 0].sum()) / losses, 4) if losses else None,
            "max_drawdown_usd": round(abs(float(dd.min())), 2),
            "average_winner_r": round(float(rr[rr > 0].mean()), 4) if (rr > 0).any() else None,
            "average_loser_r": round(float(rr[rr < 0].mean()), 4) if (rr < 0).any() else None,
            "net_pnl_usd": round(float(pnl.sum()), 2)}


def _account_ranges(session: pd.DataFrame, trade: CandidateTrade, starting_equity: float) -> list[EquityRange]:
    """Build chronological unrealized-equity ranges for one market-entry trade."""
    entry_time = pd.Timestamp(trade.entry_time)
    exit_time = pd.Timestamp(trade.exit_time)
    rows = session[(session.timestamp_utc >= entry_time) & (session.timestamp_utc <= exit_time)]
    sign = 1 if trade.direction == "long" else -1
    point_value = POINT_VALUE[trade.product]
    result: list[EquityRange] = []
    for row in rows.itertuples():
        favorable = float(row.high) if sign == 1 else float(row.low)
        adverse = float(row.low) if sign == 1 else float(row.high)
        maximum = starting_equity + sign * (favorable - trade.entry_price) * point_value - trade.commission_usd
        minimum = starting_equity + sign * (adverse - trade.entry_price) * point_value - trade.commission_usd
        is_exit_minute = row.timestamp_utc == exit_time
        result.append(EquityRange(
            row.timestamp_utc.isoformat(), trade.session_end_date, minimum, maximum,
            exposure_complete=not is_exit_minute,
            known_exit_equity=(starting_equity + trade.net_pnl_usd) if is_exit_minute else None,
        ))
    return result


def _run_product(candidate: dict[str, Any], product: str, *, slippage_ticks: int = 1, commission: float = 5.0) -> tuple[list[CandidateTrade], dict[str, Any]]:
    frame, sessions, splits, roll_sessions = _load_product(product)
    history: list[dict[str, Any]] = []
    trades: list[CandidateTrade] = []
    equity = 0.0
    compliance = ComplianceTracker()
    diagnostics = {"analyzed_sessions": 0, "roll_sessions_excluded": 0, "warmup_or_baseline_rejections": 0,
                   "signals": 0, "risk_rejections": 0, "account_breached": False,
                   "account_compliance_status": "SURVIVED", "account_model_version": MODEL_VERSION}
    for session_name in sessions:
        session = frame[frame.session_end_date.astype(str) == session_name].sort_values("timestamp_utc")
        if session.empty:
            continue
        five = _five_minutes(session)
        contract = str(session.selected_contract.iloc[0])
        summary = {"session": session_name, "contract": contract, "high": float(session.high.max()),
                   "low": float(session.low.min()), "slots": {stamp.strftime("%H:%M"): float(row.volume) for stamp, row in five.iterrows()}}
        if session_name in roll_sessions:
            diagnostics["roll_sessions_excluded"] += 1
            continue
        if session_name not in splits:
            history.append(summary)
            continue
        diagnostics["analyzed_sessions"] += 1
        if not compliance.may_trade:
            history.append(summary)
            continue
        signals = list(_signals_for_session(candidate["candidate_id"], five, history, contract))
        if not signals:
            diagnostics["warmup_or_baseline_rejections"] += 1
            history.append(summary)
            continue
        diagnostics["signals"] += 1
        direction, signal_time, extreme = signals[0]
        trade = _execute(candidate_id=candidate["candidate_id"], spec_hash=candidate["spec_sha256"],
                         product=product, session=session, split=splits[session_name], direction=direction,
                         signal_time=signal_time, stop_extreme=extreme,
                         slippage_ticks=slippage_ticks, commission=commission)
        if trade is None:
            diagnostics["risk_rejections"] += 1
        else:
            trades.append(trade)
            ranges = _account_ranges(session, trade, equity)
            if not ranges:
                compliance.mark_insufficient_evidence("no minute equity observations for completed trade")
            for observation in ranges:
                compliance.observe(observation)
                if not compliance.may_trade:
                    break
            equity += trade.net_pnl_usd
            compliance.close_trade(equity)
            receipt = compliance.receipt()
            diagnostics["account_breached"] = receipt["account_breached"]
            diagnostics["account_compliance_status"] = receipt["status"]
            diagnostics["account_compliance"] = receipt
        history.append(summary)
    return trades, diagnostics


def run_candidate_backtests() -> dict[str, Any]:
    specs = _assert_frozen()
    all_trades: list[CandidateTrade] = []
    results: dict[str, Any] = {}
    for spec in specs:
        candidate_results = {}
        for product in ("ES", "NQ"):
            trades, diagnostics = _run_product(spec, product)
            all_trades.extend(trades)
            partitions = {name: [row for row in trades if row.split == name] for name in ("development", "validation")}
            monthly = {}
            for month in sorted({row.session_end_date[:7] for row in trades}):
                monthly[month] = _metrics([row for row in trades if row.session_end_date.startswith(month)])
            stress, _ = _run_product(spec, product, slippage_ticks=2, commission=7.50)
            candidate_results[product] = {
                "diagnostics": diagnostics,
                "development": _metrics(partitions["development"]),
                "validation": _metrics(partitions["validation"]),
                "combined_visible": _metrics(trades),
                "by_month": monthly,
                "sensitivity": {
                    "baseline_1_tick_5_usd": _metrics(trades),
                    "stress_2_ticks_7_50_usd": _metrics(stress),
                },
            }
        results[spec["candidate_id"]] = {"spec_sha256": spec["spec_sha256"], "products": candidate_results}
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    ledger = REPORT_ROOT / "futures_candidate_trades_development_validation.csv"
    pd.DataFrame([asdict(row) for row in all_trades]).to_csv(ledger, index=False)
    payload = {
        "schema_version": "futures_candidate_backtests_v2", "execution_model_version": EXECUTION_MODEL_VERSION,
        "orb_fvg_spec_sha256": EXPECTED_ORB_HASH,
        "holdout_status": "SEALED_NOT_EVALUATED", "parameters_optimized": False,
        "results": results, "trade_ledger": str(ledger.relative_to(ROOT)),
        "broker_execution_enabled": False,
    }
    report = REPORT_ROOT / "futures_candidate_backtests.json"
    report.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(report.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(run_candidate_backtests(), indent=2))
