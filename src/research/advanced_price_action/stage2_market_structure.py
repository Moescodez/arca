"""Causal Stage 2 level, EMA, VWAP, breakout, and reclaim research."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.event_schema import OutcomeLabel, ResearchEvent
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage234_common import (
    apply_holm, build_feature_frame, cluster_difference, directional_outcome,
    wilson, write_json, write_jsonl,
)
from src.research.advanced_price_action.stage234_spec import build_stage234_spec


OUTPUT_ROOT = REPORT_ROOT / "e_levels_and_emas/v1"
ORDER_FLOW_ROOT = REPORT_ROOT / "d_order_flow/v1"
LEVEL_COLUMNS = {
    "PREVIOUS_SESSION_HIGH": "previous_session_high",
    "PREVIOUS_SESSION_LOW": "previous_session_low",
    "OPENING_RANGE_HIGH": "opening_range_high",
    "OPENING_RANGE_LOW": "opening_range_low",
    "SESSION_VWAP": "session_vwap",
    "EMA20": "ema20",
    "EMA50": "ema50",
    "EMA200": "ema200",
}


def _event(
    frame: pd.DataFrame, index: int, product: str, level_name: str, family: str,
    direction: str, level: float, lower: float, upper: float, spec: dict[str, Any],
    encounter_number: int, start_index: int | None = None,
) -> ResearchEvent:
    row = frame.iloc[index]
    start = frame.iloc[start_index if start_index is not None else index]
    return ResearchEvent(
        instrument=product, contract=str(row.selected_contract), exchange="XCME",
        timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
        timeframe="5m", data_source="Massive futures REST API",
        admission_status="ADMITTED_WITH_EXCLUSIONS", family=family,
        version="stage2_levels_v1", parameters_sha256=spec["spec_sha256"],
        event_start=pd.Timestamp(start.bar_end_utc).to_pydatetime(),
        formation_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
        available_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
        direction=direction,
        price_boundaries={"level": level, "zone_lower": lower, "zone_upper": upper},
        invalidation={"rule": "completed close through opposite zone boundary",
                      "price": lower if direction == "BULLISH" else upper},
        required_history={"pivot_left_right": [2, 2], "volume_prior_sessions": 63,
                          "ema_periods": [20, 50, 200]},
        feature_availability={
            "event": pd.Timestamp(row.bar_end_utc).isoformat(),
            "15m_context": pd.Timestamp(row.bar_end_utc).isoformat(),
            "60m_context": pd.Timestamp(row.bar_end_utc).isoformat(),
        },
        trend_state=f"5m={row.trend_state}:{row.trend_stage};"
                    f"15m={row['15m_trend_state']}:{row['15m_trend_stage']};"
                    f"60m={row['60m_trend_state']}:{row['60m_trend_stage']}",
        market_regime=str(row.market_regime),
        evidence={
            "level_name": level_name,
            "encounter_number_this_session": encounter_number,
            "first_encounter": encounter_number == 1,
            "close": float(row.close),
            "atr14": float(row.atr14),
            "relative_volume": None if not math.isfinite(row.relative_volume) else float(row.relative_volume),
            "volume_state": str(row.volume_state),
            "session_end_date": str(row.session_end_date),
            "bar_index": int(index),
        },
        units={"prices": "index_points", "atr14": "index_points",
               "relative_volume": "multiple_of_prior_same-clock median"},
        quality_flags=tuple(["VOLUME_BASELINE_UNAVAILABLE"] if row.volume_state == "UNKNOWN" else []),
        research_labels=("development_only", level_name, family),
    )


def detect_level_events(frame: pd.DataFrame, product: str, spec: dict[str, Any]) -> tuple[list[ResearchEvent], list[OutcomeLabel]]:
    events: list[ResearchEvent] = []
    labels: list[OutcomeLabel] = []
    horizon = spec["stage2"]["outcome_horizon_bars"]
    half_width = spec["stage2"]["zone_half_width_atr"]
    for session, group in frame.groupby("session_end_date", sort=True):
        positions = list(group.index)
        encounters: dict[str, int] = defaultdict(int)
        emitted: set[tuple[str, str, str, int]] = set()
        for level_name, column in LEVEL_COLUMNS.items():
            for position_offset, index in enumerate(positions):
                row = frame.loc[index]
                level = float(row[column]) if math.isfinite(row[column]) else math.nan
                atr = float(row.atr14) if math.isfinite(row.atr14) else math.nan
                previous_close = float(row.previous_close) if math.isfinite(row.previous_close) else math.nan
                if not all(math.isfinite(value) for value in (level, atr, previous_close)) or atr <= 0:
                    continue
                lower, upper = level - half_width * atr, level + half_width * atr
                touches = float(row.low) <= upper and float(row.high) >= lower
                if touches:
                    encounters[level_name] += 1
                encounter_number = encounters[level_name]

                bullish_break = previous_close <= upper and float(row.close) > upper
                bearish_break = previous_close >= lower and float(row.close) < lower
                breakout_direction = "BULLISH" if bullish_break else "BEARISH" if bearish_break else None
                if breakout_direction:
                    maximum = min(len(positions), position_offset + 1 + spec["stage2"]["breakout_retest_window_bars"])
                    for future_offset in range(position_offset + 1, maximum):
                        future_index = positions[future_offset]
                        future = frame.loc[future_index]
                        fail = (
                            future_offset <= position_offset + spec["stage2"]["failed_breakout_window_bars"]
                            and ((breakout_direction == "BULLISH" and future.close < lower)
                                 or (breakout_direction == "BEARISH" and future.close > upper))
                        )
                        retest = (
                            future.low <= upper and future.high >= lower
                            and ((breakout_direction == "BULLISH" and future.close > upper)
                                 or (breakout_direction == "BEARISH" and future.close < lower))
                        )
                        if not fail and not retest:
                            continue
                        family = "FAILED_BREAKOUT_RECLAIM" if fail else "BREAKOUT_RETEST"
                        direction = (
                            "BEARISH" if breakout_direction == "BULLISH" else "BULLISH"
                        ) if fail else breakout_direction
                        key = (level_name, family, direction, future_index)
                        if key not in emitted:
                            emitted.add(key)
                            event = _event(
                                frame, future_index, product, level_name, family, direction,
                                level, lower, upper, spec, max(1, encounter_number), start_index=index,
                            )
                            events.append(event)
                            outcome = directional_outcome(frame, future_index, direction, horizon)
                            labels.append(OutcomeLabel(
                                event_id=event.event_id, label_version="stage234_same_session_v1",
                                horizon_bars=horizon,
                                horizon_end=pd.Timestamp(outcome.get("horizon_end", future.bar_end_utc)).to_pydatetime(),
                                signed_return_points=(
                                    0.0 if outcome["signed_return_atr"] is None else
                                    float(outcome["signed_return_atr"]) * float(future.atr14)
                                ),
                                signed_return_atr=outcome["signed_return_atr"],
                                maximum_favorable_excursion_atr=outcome["mfe_atr"],
                                maximum_adverse_excursion_atr=outcome["mae_atr"],
                                continuation_success=outcome["directional_success"],
                                reversal_success=(
                                    None if outcome["directional_success"] is None
                                    else not outcome["directional_success"]
                                ),
                                censored=outcome["censored"],
                            ))
                        break

                if touches and not breakout_direction:
                    if previous_close > upper and row.close > upper and row.close > row.open:
                        direction = "BULLISH"
                    elif previous_close < lower and row.close < lower and row.close < row.open:
                        direction = "BEARISH"
                    else:
                        continue
                    key = (level_name, "REJECTION", direction, index)
                    if key in emitted:
                        continue
                    emitted.add(key)
                    event = _event(
                        frame, index, product, level_name, "REJECTION", direction,
                        level, lower, upper, spec, encounter_number,
                    )
                    events.append(event)
                    outcome = directional_outcome(frame, index, direction, horizon)
                    labels.append(OutcomeLabel(
                        event_id=event.event_id, label_version="stage234_same_session_v1",
                        horizon_bars=horizon,
                        horizon_end=pd.Timestamp(outcome.get("horizon_end", row.bar_end_utc)).to_pydatetime(),
                        signed_return_points=(0.0 if outcome["signed_return_atr"] is None else
                                              float(outcome["signed_return_atr"]) * atr),
                        signed_return_atr=outcome["signed_return_atr"],
                        maximum_favorable_excursion_atr=outcome["mfe_atr"],
                        maximum_adverse_excursion_atr=outcome["mae_atr"],
                        continuation_success=outcome["directional_success"],
                        reversal_success=(None if outcome["directional_success"] is None
                                          else not outcome["directional_success"]),
                        censored=outcome["censored"],
                    ))
    unique_events = {event.event_id: event for event in events}
    unique_labels = {label.event_id: label for label in labels}
    ordered_events = list(unique_events.values())
    return ordered_events, [unique_labels[event.event_id] for event in ordered_events]


def _matched_control(frame: pd.DataFrame, event: ResearchEvent, occupied: set[int]) -> dict[str, Any] | None:
    index = int(event.evidence["bar_index"])
    row = frame.loc[index]
    volume_available = row.volume_state != "UNKNOWN"
    candidates = frame.loc[
        (frame.clock_bin_30m == row.clock_bin_30m)
        & (frame["15m_trend_state"] == row["15m_trend_state"])
        & ((frame.volume_state != "UNKNOWN") == volume_available)
        & (frame.session_end_date != row.session_end_date)
        & (~frame.index.isin(occupied))
    ]
    if candidates.empty:
        return None
    digest = int(hashlib.sha256(event.event_id.encode()).hexdigest()[:12], 16)
    control_index = int(candidates.index[digest % len(candidates)])
    outcome = directional_outcome(
        frame, control_index, event.direction, build_stage234_spec()["stage2"]["outcome_horizon_bars"]
    )
    if outcome["censored"] or outcome["directional_success"] is None:
        return None
    control = frame.loc[control_index]
    return {"event_id": event.event_id, "session": str(control.session_end_date),
            "directional_success": float(outcome["directional_success"]),
            "signed_return_atr": outcome["signed_return_atr"]}


def summarize(
    product: str, frame: pd.DataFrame, events: list[ResearchEvent], labels: list[OutcomeLabel],
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    label_map = {label.event_id: label for label in labels}
    event_rows = []
    for event in events:
        label = label_map[event.event_id]
        if label.censored or label.continuation_success is None:
            continue
        event_rows.append({
            "event_id": event.event_id, "instrument": product,
            "level_name": event.evidence["level_name"], "family": event.family,
            "direction": event.direction, "session": event.evidence["session_end_date"],
            "volume_state": event.evidence["volume_state"],
            "first_encounter": event.evidence["first_encounter"],
            "directional_success": float(label.continuation_success),
            "signed_return_atr": label.signed_return_atr,
            "mfe_atr": label.maximum_favorable_excursion_atr,
            "mae_atr": label.maximum_adverse_excursion_atr,
        })
    data = pd.DataFrame(event_rows)
    summaries = []
    comparisons = []
    occupied = {int(event.evidence["bar_index"]) for event in events}
    for (level_name, family), group in data.groupby(["level_name", "family"]):
        successes = int(group.directional_success.sum())
        summaries.append({
            "instrument": product, "level_name": level_name, "family": family,
            "events": len(group), "sessions": int(group.session.nunique()),
            "success_rate": round(successes / len(group), 6),
            "success_rate_wilson95": wilson(successes, len(group)),
            "mean_signed_return_atr": round(float(group.signed_return_atr.mean()), 6),
            "mean_mfe_atr": round(float(group.mfe_atr.mean()), 6),
            "mean_mae_atr": round(float(group.mae_atr.mean()), 6),
            "elevated_or_exceptional_share": round(float(
                group.volume_state.isin(["ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"]).mean()
            ), 6),
            "first_encounter_share": round(float(group.first_encounter.mean()), 6),
        })
        event_objects = [event for event in events if event.evidence["level_name"] == level_name
                         and event.family == family and event.event_id in set(group.event_id)]
        controls = [value for value in (
            _matched_control(frame, event, occupied) for event in event_objects
        ) if value is not None]
        control = pd.DataFrame(controls)
        if control.empty:
            comparison = {"difference": None, "cluster_bootstrap_ci95": [None, None],
                          "bootstrap_sign_p": None}
        else:
            comparison = cluster_difference(group, control, "directional_success")
        comparisons.append({
            "instrument": product, "level_name": level_name, "family": family,
            "event_count": len(group), "control_count": len(control),
            "event_sessions": int(group.session.nunique()),
            "control_sessions": int(control.session.nunique()) if not control.empty else 0,
            "event_success_rate": round(float(group.directional_success.mean()), 6),
            "control_success_rate": round(float(control.directional_success.mean()), 6)
            if not control.empty else None,
            **comparison,
            "minimum_sample_met": bool(
                len(group) >= 30 and len(control) >= 30 and group.session.nunique() >= 20
                and (not control.empty and control.session.nunique() >= 20)
            ),
        })
    return pd.DataFrame(summaries), comparisons


def _order_flow_receipt(spec: dict[str, Any]) -> dict[str, Any]:
    receipt = {
        "schema_version": "advanced_price_action_order_flow_capability_v1",
        "spec_sha256": spec["spec_sha256"],
        "status": spec["order_flow"]["status"],
        "available": [
            "aggregate one-minute OHLCV", "same-clock relative-volume proxy",
            "objective sweep/reclaim and high-volume rejection price proxies",
        ],
        "unavailable": [
            "exchange aggressor-side trades", "time-aligned bid/ask quotes",
            "historical market-by-price depth", "order-event reconstruction",
            "authorized historical TradingView footprint export",
        ],
        "claim_boundary": spec["order_flow"]["proxy_policy"],
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    write_json(ORDER_FLOW_ROOT / "capability.json", receipt)
    return receipt


def _reconcile_native_entries() -> dict[str, Any]:
    from src.research.advanced_price_action.trade_management import _native_rows

    native = _native_rows()
    admitted = set(build_feature_frame("M2K", 5).session_end_date.astype(str))
    excluded = [
        {"trade_number": row["trade_number"],
         "entry_time": row["entry_time"].isoformat(),
         "session": row["entry_time"].strftime("%Y-%m-%d"),
         "reason": "regular-session minute gap caused full-session admission exclusion"}
        for row in native if row["entry_time"].strftime("%Y-%m-%d") not in admitted
    ]
    return {
        "native_sizing_ledger_trades": len(native),
        "stage1_complete_admitted_session_trades": len(native) - len(excluded),
        "difference": len(excluded), "excluded_trades": excluded,
        "interpretation": (
            "The 186-trade TradingView sizing result remains intact. The independent Massive replay uses "
            "181 because five M2K sessions each failed admission for missing regular-session minutes."
        ),
        "frozen_reports_modified": False,
    }


def run_stage2() -> dict[str, Any]:
    spec = build_stage234_spec()
    all_events, all_labels, summaries, comparisons = [], [], [], []
    for product in spec["products"]:
        frame = build_feature_frame(product, 5)
        events, labels = detect_level_events(frame, product, spec)
        summary, product_comparisons = summarize(product, frame, events, labels)
        all_events.extend(events)
        all_labels.extend(labels)
        summaries.append(summary)
        comparisons.extend(product_comparisons)
    apply_holm(comparisons)
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUTPUT_ROOT / "events.jsonl.gz", [event.to_dict() for event in all_events])
    write_jsonl(OUTPUT_ROOT / "outcome_labels.jsonl.gz", [label.to_dict() for label in all_labels])
    pd.concat(summaries, ignore_index=True).to_csv(OUTPUT_ROOT / "summary.csv", index=False)
    pd.DataFrame(comparisons).to_csv(OUTPUT_ROOT / "matched_comparisons.csv", index=False)
    reconciliation = _reconcile_native_entries()
    write_json(OUTPUT_ROOT / "native_181_vs_186_reconciliation.json", reconciliation)
    order_flow = _order_flow_receipt(spec)
    result = {
        "schema_version": "advanced_price_action_stage2_results_v1",
        "spec_sha256": spec["spec_sha256"],
        "events": len(all_events), "outcome_labels": len(all_labels),
        "comparisons": len(comparisons),
        "robust_associations": sum(row["survives_holm_and_sample_gate"] for row in comparisons),
        "reconciliation": reconciliation, "order_flow": order_flow,
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    write_json(OUTPUT_ROOT / "results.json", result)
    return result


if __name__ == "__main__":
    print(json.dumps(run_stage2(), indent=2, sort_keys=True))
