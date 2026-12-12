"""Frozen bounded NQ indicator-filter experiment and development replay."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.exploratory_futures.engine import (
    ExploratoryTrade, _bars5, _execute, _load_development, _metrics, _regime, _summary,
)
from src.backtest.exploratory_futures.specs import build_exploratory_specs
from src.backtest.futures_acquisition import ROOT
from src.backtest.strategy_qualification_protocol import break_even_extra_cost, tail_risk_stress
from src.research.experiment_registry import read_registry, record_experiment_outcome, register_experiment

OUT = ROOT / "reports/futures/indicator_filter_experiment"
FROZEN_AT = "2026-10-25T20:57:34Z"
BASE_SPEC = next(row for row in build_exploratory_specs()
                 if row["candidate_id"] == "explore-opening-range-continuation-v1")
CONFIGS = {
    "A_original": [],
    "B_elevated_rvol": ["relative_volume_gte_1.5"],
    "C_directional_sma20": ["long_close_gt_sma20_short_close_lt_sma20"],
    "D_directional_session_vwap": ["long_close_gt_vwap_short_close_lt_vwap"],
    "E_elevated_rvol_and_sma20": ["relative_volume_gte_1.5", "long_close_gt_sma20_short_close_lt_sma20"],
}
COSTS = {"base": {"slippage_ticks": 1, "commission": 5.0},
         "plus_1_tick_per_side": {"slippage_ticks": 2, "commission": 5.0},
         "plus_2_ticks_per_side": {"slippage_ticks": 3, "commission": 5.0}}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


PLAN = {
    "schema_version": "indicator_filter_experiment_v1",
    "frozen_at_utc": FROZEN_AT,
    "research_classification": "EXPLORATORY_DEVELOPMENT_POST_SELECTION",
    "base_strategy_id": BASE_SPEC["candidate_id"], "base_strategy_sha256": BASE_SPEC["spec_sha256"],
    "instrument": "NQ", "timeframe": "1-minute execution / ET-aligned completed 5-minute decisions",
    "partition": "admitted development only; validation and holdout sealed",
    "configurations": CONFIGS, "cost_scenarios": COSTS,
    "decision_price": "completed signal five-minute bar close",
    "strict_alignment": "equality rejects directional SMA/VWAP variants",
    "relative_volume": "current completed five-minute volume / median identical clock-start volume of prior 20 admitted non-roll same-contract sessions; current bar excluded from denominator",
    "sma20": "simple average of prior/current 20 completed five-minute closes, continuous only within exact contract; reset at contract change",
    "vwap": "causal RTH cumulative HLC3*volume / volume, reset at 09:30 America/New_York",
    "warmup": "base 20 prior same-contract session-slot observations is calculation-required; no sealed-data initialization",
    "roll": "frozen admitted continuous-series causal prior-session volume roll; roll sessions excluded",
    "sessions": "09:30-16:00 America/New_York; early close, roll, and failed-admission sessions excluded",
    "missing_indicator": "explicit rejection; never a zero-return trade",
    "execution": BASE_SPEC["execution"],
    "chronological_subperiod_rule": "five contiguous equal-count slices of eligible development sessions, boundaries fixed before outcomes",
    "primary_endpoint": "paired difference in costed net USD per eligible session versus A_original",
    "uncertainty": "circular moving-block bootstrap of paired session differences; block=floor(sqrt(n)), seed=20261025, 10000 resamples",
    "repository_head": "ef9b09b87a4b96ad7d26af49c5985d1dcd5d1886",
    "data_manifest_sha256": "47ab800dff5fa11e8cb1d8b1d4bc34c6d48b8b4c10fb4b2becca09d335560a26",
    "indicator_source_sha256": "b26c8ce8d4fadd3e1dd7d6432e23a27d3cd4c2a146ba1f59be598dbd27307799",
    "broker_execution_enabled": False,
}
PLAN["plan_sha256"] = _digest(PLAN)


def register_plan() -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    plan_path = OUT / "frozen_plan.json"
    if plan_path.exists() and json.loads(plan_path.read_text()) != PLAN:
        raise RuntimeError("frozen experiment plan conflict")
    if not plan_path.exists():
        plan_path.write_text(json.dumps(PLAN, indent=2) + "\n", encoding="utf-8")
    added = 0
    for name, filters in CONFIGS.items():
        spec_hash = _digest({"plan": PLAN["plan_sha256"], "configuration": name, "filters": filters})
        added += register_experiment(hypothesis=f"Bounded NQ OR-continuation configuration {name}",
            strategy_id=f"{BASE_SPEC['candidate_id']}::{name}", spec_sha256=spec_hash,
            parameters={"base_spec_sha256": BASE_SPEC["spec_sha256"], "filters": filters,
                        "cost_scenarios": COSTS, "plan_sha256": PLAN["plan_sha256"]},
            instrument="NQ", timeframe="1min/5min", partition="development_only_post_selection",
            status="PREREGISTERED_EXPLORATORY", timestamp=FROZEN_AT, outcome=None,
            source="reports/futures/indicator_filter_experiment/frozen_plan.json")
    return {"plan_sha256": PLAN["plan_sha256"], "registered": added, "configurations": len(CONFIGS)}


def _scan_candidates(bars: pd.DataFrame, history: list[dict[str, Any]], contract: str,
                     closes: list[float], configuration: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                   (bars.index.time < pd.Timestamp("10:00").time())]
    decisions: list[dict[str, Any]] = []
    if len(opening) != 6:
        return None, [{"status": "rejected", "reason": "incomplete_opening_range"}]
    top, bottom = float(opening.high.max()), float(opening.low.min())
    running_close = list(closes)
    for stamp, bar in bars.iterrows():
        running_close.append(float(bar.close))
        if not (pd.Timestamp("10:05").time() <= bar.end.time() <= pd.Timestamp("11:30").time()):
            continue
        long, short = float(bar.close) >= top + .25, float(bar.close) <= bottom - .25
        if long == short:
            continue
        direction = "long" if long else "short"
        slot = stamp.strftime("%H:%M")
        volumes = [row["slots"].get(slot) for row in history if row["contract"] == contract]
        volumes = [float(value) for value in volumes if value is not None]
        baseline = float(np.median(volumes[-20:])) if len(volumes) >= 20 else None
        ratio = None if baseline in (None, 0) else float(bar.volume / baseline)
        sma = float(np.mean(running_close[-20:])) if len(running_close) >= 20 else None
        vwap = float(bar.vwap)
        reason = None
        if baseline is None:
            reason = "same_contract_volume_warmup"
        elif float(bar.volume) < baseline:
            reason = "base_volume_confirmation_failed"
        elif "relative_volume_gte_1.5" in CONFIGS[configuration] and ratio < 1.5:
            reason = "elevated_relative_volume_failed"
        elif "long_close_gt_sma20_short_close_lt_sma20" in CONFIGS[configuration] and sma is None:
            reason = "sma20_unavailable"
        elif "long_close_gt_sma20_short_close_lt_sma20" in CONFIGS[configuration] and not (
                (direction == "long" and float(bar.close) > sma) or
                (direction == "short" and float(bar.close) < sma)):
            reason = "directional_sma20_failed"
        elif "long_close_gt_vwap_short_close_lt_vwap" in CONFIGS[configuration] and not (
                (direction == "long" and float(bar.close) > vwap) or
                (direction == "short" and float(bar.close) < vwap)):
            reason = "directional_vwap_failed"
        decisions.append({"timestamp": bar.end.tz_convert("UTC").isoformat(), "direction": direction,
                          "decision_close": float(bar.close), "relative_volume": ratio, "sma20": sma,
                          "session_vwap": vwap, "status": "accepted" if reason is None else "rejected",
                          "reason": reason})
        if reason is None:
            return {"direction": direction, "time": bar.end,
                    "stop_extreme": float(bar.low if long else bar.high), "target": None}, decisions
    if not decisions:
        decisions.append({"status": "no_signal", "reason": "no_opening_range_breakout"})
    return None, decisions


def _run_cell(configuration: str, scenario: str, frame: pd.DataFrame, sessions: list[str], rolls: set[str]) -> tuple[list[ExploratoryTrade], list[dict[str, Any]]]:
    history: list[dict[str, Any]] = []
    closes: dict[str, list[float]] = {}
    trades: list[ExploratoryTrade] = []
    rows: list[dict[str, Any]] = []
    equity = peak = 0.0
    breached = False
    cost = COSTS[scenario]
    for day in sessions:
        minutes = frame[frame.session_end_date.astype(str).eq(day)].sort_values("timestamp_utc")
        if minutes.empty:
            continue
        contract = str(minutes.selected_contract.iloc[0])
        bars = _bars5(minutes)
        summary = _summary(minutes, bars)
        if day in rolls:
            rows.append({"configuration": configuration, "scenario": scenario, "session": day,
                         "contract": contract, "eligible_session": False, "status": "excluded",
                         "reason": "roll_session", "net_pnl_usd": None})
            continue
        signal, decisions = _scan_candidates(bars, history, contract, closes.get(contract, []), configuration)
        trade, status = None, "no_signal"
        if signal is not None and breached:
            status = "trailing_drawdown_account_closed"
        elif signal is not None:
            trade, status = _execute(BASE_SPEC, "NQ", minutes, signal, _regime(history),
                                     slippage=cost["slippage_ticks"], commission=cost["commission"])
        if trade is not None:
            trades.append(trade)
            equity += trade.net_pnl_usd
            peak = max(peak, equity)
            breached = peak - equity > 2000.0
        rows.append({"configuration": configuration, "scenario": scenario, "session": day,
                     "contract": contract, "eligible_session": True, "status": status,
                     "reason": None if trade else status, "setup_decisions": decisions,
                     "accepted_setups": sum(row.get("status") == "accepted" for row in decisions),
                     "rejected_setups": sum(row.get("status") == "rejected" for row in decisions),
                     "ambiguous_bar": _has_ambiguous_bar(minutes, trade),
                     "trade": None if trade is None else asdict(trade),
                     "net_pnl_usd": 0.0 if trade is None else trade.net_pnl_usd})
        history.append(summary)
        closes.setdefault(contract, []).extend(float(value) for value in bars.close)
    return trades, rows


def _paired_ci(values: np.ndarray) -> dict[str, Any]:
    if len(values) < 20:
        return {"status": "INSUFFICIENT_EVIDENCE", "n": len(values), "ci95": None}
    rng = np.random.default_rng(20261025)
    block = max(2, int(math.sqrt(len(values))))
    draws = []
    for _ in range(10000):
        starts = rng.integers(0, len(values), math.ceil(len(values) / block))
        ids = np.concatenate([(start + np.arange(block)) % len(values) for start in starts])[:len(values)]
        draws.append(float(values[ids].mean()))
    return {"status": "EXPLORATORY", "n": len(values), "block_size": block, "seed": 20261025,
            "resamples": 10000, "ci95": [float(value) for value in np.percentile(draws, [2.5, 97.5])]}


def _has_ambiguous_bar(minutes: pd.DataFrame, trade: ExploratoryTrade | None) -> bool:
    """Identify bars touching both frozen stop and target; execution stays stop-first."""
    if trade is None:
        return False
    start = pd.Timestamp(trade.entry_time)
    end = pd.Timestamp(trade.exit_time)
    active = minutes[(minutes.timestamp_utc >= start) & (minutes.timestamp_utc <= end)]
    if trade.direction == "long":
        return bool(((active.low <= trade.stop_price) & (active.high >= trade.target_price)).any())
    return bool(((active.high >= trade.stop_price) & (active.low <= trade.target_price)).any())


def _cell_metrics(trades: list[ExploratoryTrade], rows: list[dict[str, Any]]) -> dict[str, Any]:
    eligible = [row for row in rows if row["eligible_session"]]
    pnl = np.array([trade.net_pnl_usd for trade in trades], dtype=float)
    rr = np.array([trade.net_r for trade in trades], dtype=float)
    positive = pnl[pnl > 0]
    base = _metrics(trades)
    base.update({"admitted_eligible_sessions": len(eligible), "trade_sessions": len({t.session_end_date for t in trades}),
                 "accepted_setups": sum(row.get("accepted_setups", 0) for row in eligible),
                 "rejected_setups": sum(row.get("rejected_setups", 0) for row in eligible),
                 "net_pnl_per_eligible_session": float(pnl.sum() / len(eligible)) if eligible else None,
                 "average_win_r": float(rr[rr > 0].mean()) if (rr > 0).any() else None,
                 "average_loss_r": float(rr[rr < 0].mean()) if (rr < 0).any() else None,
                 "worst_trade_usd": float(pnl.min()) if len(pnl) else None,
                 "worst_session_usd": float(min((row["net_pnl_usd"] for row in eligible), default=0)),
                 "ambiguous_bar_trades": sum(bool(row.get("ambiguous_bar")) for row in eligible),
                 "largest_trade_profit_concentration": float(positive.max() / positive.sum()) if len(positive) else None,
                 "largest_session_profit_concentration": float(positive.max() / positive.sum()) if len(positive) else None,
                 "by_regime": {regime: _metrics([trade for trade in trades if trade.regime == regime])
                               for regime in sorted({trade.regime for trade in trades})},
                 "tail_risk": tail_risk_stress(rr), "break_even_cost": break_even_extra_cost(pnl)})
    return base


def run_experiment() -> dict[str, Any]:
    register_plan()
    frame, sessions, rolls = _load_development("NQ")
    eligible_days = [day for day in sessions if day not in rolls]
    chunks = np.array_split(np.array(eligible_days), 5)
    subperiods = [{"id": index + 1, "start": str(chunk[0]), "end": str(chunk[-1]), "sessions": len(chunk)}
                  for index, chunk in enumerate(chunks) if len(chunk)]
    all_rows, all_trades, cells = [], [], {}
    for scenario in COSTS:
        scenario_rows = {}
        for configuration in CONFIGS:
            trades, rows = _run_cell(configuration, scenario, frame, sessions, rolls)
            all_rows.extend(rows)
            all_trades.extend({"configuration": configuration, "scenario": scenario, **asdict(trade)}
                              for trade in trades)
            scenario_rows[configuration] = rows
            cells[f"{configuration}|{scenario}"] = _cell_metrics(trades, rows)
        baseline = {row["session"]: row["net_pnl_usd"] for row in scenario_rows["A_original"] if row["eligible_session"]}
        for configuration in CONFIGS:
            current = {row["session"]: row["net_pnl_usd"] for row in scenario_rows[configuration] if row["eligible_session"]}
            days = sorted(set(baseline) & set(current))
            differences = np.array([current[day] - baseline[day] for day in days], dtype=float)
            cells[f"{configuration}|{scenario}"]["paired_improvement_usd_per_session"] = float(differences.mean())
            cells[f"{configuration}|{scenario}"]["paired_uncertainty"] = _paired_ci(differences)
            cells[f"{configuration}|{scenario}"]["subperiods"] = []
            for period in subperiods:
                selected = [row for row in scenario_rows[configuration] if row["eligible_session"] and
                            period["start"] <= row["session"] <= period["end"]]
                period_trades = [ExploratoryTrade(**row["trade"]) for row in selected if row.get("trade")]
                cells[f"{configuration}|{scenario}"]["subperiods"].append({**period,
                    "trades": len(period_trades), "net_pnl_usd": sum(t.net_pnl_usd for t in period_trades)})
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(all_trades).to_csv(OUT / "trades.csv", index=False)
    flat_rows = [{**{k: v for k, v in row.items() if k not in {"setup_decisions", "trade"}},
                  "setup_decisions_json": json.dumps(row.get("setup_decisions")),
                  "trade_json": json.dumps(row.get("trade"), default=str)} for row in all_rows]
    pd.DataFrame(flat_rows).to_csv(OUT / "sessions.csv", index=False)
    payload = {"schema_version": "indicator_filter_results_v1", "plan_sha256": PLAN["plan_sha256"],
               "classification": PLAN["research_classification"], "date_range": [eligible_days[0], eligible_days[-1]],
               "admitted_development_sessions": len(eligible_days), "subperiods": subperiods, "cells": cells,
               "validation": "SEALED_NOT_EVALUATED", "holdout": "SEALED_NOT_EVALUATED",
               "tradingview_parity": "UNVERIFIED_NOT_REQUIRED_FOR_INDEPENDENT_LOCAL_CALCULATIONS",
               "broker_execution_enabled": False}
    recorded_at = datetime.now(timezone.utc).isoformat()
    for configuration in CONFIGS:
        outcome = {
            "trial_classification": "control_rerun" if configuration == "A_original" else "hypothesis_configuration_search",
            "cost_scenarios_classification": "execution_sensitivity_not_independent_replication",
            "cells": {scenario: cells[f"{configuration}|{scenario}"] for scenario in COSTS},
            "classification": PLAN["research_classification"],
        }
        record_experiment_outcome(
            strategy_id=f"{BASE_SPEC['candidate_id']}::{configuration}",
            plan_sha256=PLAN["plan_sha256"], outcome=outcome,
            status="DEVELOPMENT_EXPLORATORY_COMPLETE", recorded_at=recorded_at,
            source="reports/futures/indicator_filter_experiment/results.json",
        )
    registry = read_registry()
    payload["registry_references"] = [
        {"event_id": row["event_id"], "event_type": row["event_type"],
         "experiment_id": row["experiment_id"], "strategy_id": row.get("strategy_id")}
        for row in registry if row.get("plan_sha256") == PLAN["plan_sha256"]
        or row.get("parameters", {}).get("plan_sha256") == PLAN["plan_sha256"]
    ]
    (OUT / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--register-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(register_plan() if args.register_only else run_experiment(), indent=2))


if __name__ == "__main__":
    main()
