"""Causal Stage 3 candlestick and classical chart-pattern research.

Pattern recognition is deliberately separated from forward outcome labels.  A
pattern exists only after the confirming bar has closed; confirmed pivots are
available two bars after their source bar under the frozen specification.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

from src.research.advanced_price_action.event_schema import OutcomeLabel, ResearchEvent
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage234_common import (
    apply_holm, build_feature_frame, cluster_difference, directional_outcome,
    wilson, write_json, write_jsonl,
)
from src.research.advanced_price_action.stage234_spec import build_stage234_spec


CANDLE_ROOT = REPORT_ROOT / "f_candlesticks/v1"
CHART_ROOT = REPORT_ROOT / "g_chart_patterns/v1"


def _shape(row: pd.Series) -> dict[str, float]:
    span = max(0.0, float(row.high) - float(row.low))
    body = abs(float(row.close) - float(row.open))
    return {
        "range": span,
        "body": body,
        "upper": float(row.high) - max(float(row.open), float(row.close)),
        "lower": min(float(row.open), float(row.close)) - float(row.low),
    }


def _candle_matches(group: pd.DataFrame, offset: int) -> list[tuple[str, str, int]]:
    """Return (pattern, expected direction, formation-start offset)."""
    row = group.iloc[offset]
    previous = group.iloc[offset - 1] if offset >= 1 else None
    current_shape = _shape(row)
    if current_shape["range"] <= 0 or previous is None:
        return []
    prior_trend = str(previous.trend_state)
    matches: list[tuple[str, str, int]] = []
    bull, bear = row.close > row.open, row.close < row.open
    previous_bull, previous_bear = previous.close > previous.open, previous.close < previous.open
    bullish_context, bearish_context = prior_trend == "BEARISH", prior_trend == "BULLISH"

    if bullish_context and previous_bear and bull:
        if row.open > previous.close and row.close < previous.open:
            matches.append(("BULLISH_HARAMI", "BULLISH", offset - 1))
        if row.open <= previous.close and row.close >= previous.open:
            matches.append(("BULLISH_ENGULFING", "BULLISH", offset - 1))
    if bearish_context and previous_bull and bear:
        if row.open < previous.close and row.close > previous.open:
            matches.append(("BEARISH_HARAMI", "BEARISH", offset - 1))
        if row.open >= previous.close and row.close <= previous.open:
            matches.append(("BEARISH_ENGULFING", "BEARISH", offset - 1))

    body_floor = max(current_shape["body"], 1e-12)
    if (bullish_context and current_shape["body"] <= .35 * current_shape["range"]
            and current_shape["lower"] >= 2 * body_floor
            and current_shape["upper"] <= body_floor):
        matches.append(("HAMMER", "BULLISH", offset))
    if (bearish_context and current_shape["body"] <= .35 * current_shape["range"]
            and current_shape["upper"] >= 2 * body_floor
            and current_shape["lower"] <= body_floor):
        matches.append(("SHOOTING_STAR", "BEARISH", offset))
    if current_shape["body"] <= .10 * current_shape["range"]:
        if bullish_context:
            matches.append(("DOJI_REVERSAL", "BULLISH", offset))
        elif bearish_context:
            matches.append(("DOJI_REVERSAL", "BEARISH", offset))

    if offset >= 2:
        first, middle = group.iloc[offset - 2], previous
        first_shape, middle_shape = _shape(first), _shape(middle)
        first_prior = str(group.iloc[offset - 3].trend_state) if offset >= 3 else "NEUTRAL"
        if first_shape["range"] > 0 and middle_shape["range"] > 0:
            strong_first = first_shape["body"] >= .50 * first_shape["range"]
            small_middle = middle_shape["body"] <= .30 * middle_shape["range"]
            midpoint = (float(first.open) + float(first.close)) / 2
            if (first_prior == "BEARISH" and strong_first and first.close < first.open
                    and small_middle and bull and row.close > midpoint):
                matches.append(("MORNING_STAR", "BULLISH", offset - 2))
            if (first_prior == "BULLISH" and strong_first and first.close > first.open
                    and small_middle and bear and row.close < midpoint):
                matches.append(("EVENING_STAR", "BEARISH", offset - 2))
    return matches


def _nearby_levels(row: pd.Series, half_width: float) -> list[str]:
    if not math.isfinite(float(row.atr14)) or row.atr14 <= 0:
        return []
    result = []
    columns = {
        "PREVIOUS_SESSION_HIGH": "previous_session_high", "PREVIOUS_SESSION_LOW": "previous_session_low",
        "OPENING_RANGE_HIGH": "opening_range_high", "OPENING_RANGE_LOW": "opening_range_low",
        "SESSION_VWAP": "session_vwap", "EMA20": "ema20", "EMA50": "ema50", "EMA200": "ema200",
    }
    for name, column in columns.items():
        value = getattr(row, column)
        if math.isfinite(float(value)) and abs(float(row.close) - float(value)) <= half_width * float(row.atr14):
            result.append(name)
    return result


def _event(frame: pd.DataFrame, index: int, start_index: int, product: str, timeframe: int,
           pattern: str, direction: str, family: str, spec: dict[str, Any], extra: dict[str, Any]) -> ResearchEvent:
    row, start = frame.loc[index], frame.loc[start_index]
    evidence = {
        "pattern": pattern, "close": float(row.close), "atr14": float(row.atr14),
        "relative_volume": None if not math.isfinite(float(row.relative_volume)) else float(row.relative_volume),
        "volume_state": str(row.volume_state), "session_end_date": str(row.session_end_date),
        "bar_index": int(index), "nearby_levels": _nearby_levels(row, spec["stage2"]["zone_half_width_atr"]),
        "prior_trend": str(frame.loc[index - 1].trend_state) if index > frame.index.min() else "NEUTRAL",
        **extra,
    }
    return ResearchEvent(
        instrument=product, contract=str(row.selected_contract), exchange="XCME",
        timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
        timeframe=f"{timeframe}m", data_source="Massive futures REST API",
        admission_status="ADMITTED_WITH_EXCLUSIONS", family=family,
        version="stage3_patterns_v1", parameters_sha256=spec["spec_sha256"],
        event_start=pd.Timestamp(start.bar_end_utc).to_pydatetime(),
        formation_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
        available_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(), direction=direction,
        price_boundaries={"confirmation_close": float(row.close)},
        invalidation={"rule": "descriptive formation; no executable stop was preregistered"},
        required_history={"pivot_left_right": [2, 2], "volume_prior_sessions": 63},
        feature_availability={"pattern": pd.Timestamp(row.bar_end_utc).isoformat()},
        trend_state=f"{row.trend_state}:{row.trend_stage}", market_regime=str(row.market_regime),
        evidence=evidence,
        units={"prices": "index_points", "atr14": "index_points", "relative_volume": "prior_same_clock_multiple"},
        quality_flags=tuple(["VOLUME_BASELINE_UNAVAILABLE"] if row.volume_state == "UNKNOWN" else []),
        research_labels=("development_only", family, pattern),
    )


def _label(frame: pd.DataFrame, index: int, event: ResearchEvent, horizon: int) -> OutcomeLabel:
    row = frame.loc[index]
    outcome = directional_outcome(frame, index, event.direction, horizon)
    return OutcomeLabel(
        event_id=event.event_id, label_version="stage234_same_session_v1", horizon_bars=horizon,
        horizon_end=pd.Timestamp(outcome.get("horizon_end", row.bar_end_utc)).to_pydatetime(),
        signed_return_points=(0.0 if outcome["signed_return_atr"] is None else
                              float(outcome["signed_return_atr"]) * float(row.atr14)),
        signed_return_atr=outcome["signed_return_atr"],
        maximum_favorable_excursion_atr=outcome["mfe_atr"],
        maximum_adverse_excursion_atr=outcome["mae_atr"],
        continuation_success=outcome["directional_success"],
        reversal_success=None if outcome["directional_success"] is None else not outcome["directional_success"],
        censored=outcome["censored"],
    )


def detect_candles(frame: pd.DataFrame, product: str, timeframe: int,
                   spec: dict[str, Any]) -> tuple[list[ResearchEvent], list[OutcomeLabel]]:
    events, labels = [], []
    horizon = spec["stage3"]["outcome_horizon_bars"][str(timeframe)]
    for _, group in frame.groupby(["selected_contract", "session_end_date"], sort=True):
        positions = list(group.index)
        local = frame.loc[positions].reset_index()
        for offset in range(1, len(local)):
            index = int(local.loc[offset, "index"])
            for pattern, direction, start_offset in _candle_matches(local, offset):
                start_index = int(local.loc[start_offset, "index"])
                event = _event(frame, index, start_index, product, timeframe, pattern, direction,
                               "CANDLESTICK", spec, {})
                events.append(event)
                labels.append(_label(frame, index, event, horizon))
    unique = {event.event_id: event for event in events}
    label_map = {label.event_id: label for label in labels}
    ordered = list(unique.values())
    return ordered, [label_map[event.event_id] for event in ordered]


def _confirmed_pivots(group: pd.DataFrame, offset: int, kind: str) -> list[tuple[int, float]]:
    column = "confirmed_high_price" if kind == "high" else "confirmed_low_price"
    values = group[column].to_numpy(dtype=float, copy=False)[:offset + 1]
    available_positions = np.flatnonzero(np.isfinite(values) & (np.arange(len(values)) >= 2))
    # The stored source position is contract-segment-relative, whereas this
    # detector is deliberately session-bounded. Under the frozen two-right-bar
    # rule the local source is exactly two bars before availability.
    return [(int(position - 2), float(values[position])) for position in available_positions]


def _chart_matches(group: pd.DataFrame, offset: int, tolerance: float,
                   spec: dict[str, Any]) -> list[tuple[str, str, int, dict[str, Any]]]:
    """Deterministic confirmations using only pivots available at ``offset``."""
    row = group.iloc[offset]
    atr = float(row.atr14)
    if not math.isfinite(atr) or atr <= 0 or offset < 2:
        return []
    tol = tolerance * atr
    previous_close = float(group.iloc[offset - 1].close)
    highs, lows = _confirmed_pivots(group, offset, "high"), _confirmed_pivots(group, offset, "low")
    minimum_sep = spec["stage3"]["chart_rules"]["minimum_pivot_separation_bars"]
    result: list[tuple[str, str, int, dict[str, Any]]] = []

    if len(highs) >= 2:
        first, second = highs[-2], highs[-1]
        between_lows = [pivot for pivot in lows if first[0] < pivot[0] < second[0]]
        if second[0] - first[0] >= minimum_sep and abs(second[1] - first[1]) <= tol and between_lows:
            neckline = min(value for _, value in between_lows)
            if previous_close >= neckline and row.close < neckline:
                result.append(("DOUBLE_TOP", "BEARISH", first[0], {"boundary": neckline}))
    if len(lows) >= 2:
        first, second = lows[-2], lows[-1]
        between_highs = [pivot for pivot in highs if first[0] < pivot[0] < second[0]]
        if second[0] - first[0] >= minimum_sep and abs(second[1] - first[1]) <= tol and between_highs:
            neckline = max(value for _, value in between_highs)
            if previous_close <= neckline and row.close > neckline:
                result.append(("DOUBLE_BOTTOM", "BULLISH", first[0], {"boundary": neckline}))

    if len(highs) >= 3:
        a, b, c = highs[-3:]
        neckline_lows = [pivot for pivot in lows if a[0] < pivot[0] < c[0]]
        separated = b[0] - a[0] >= minimum_sep and c[0] - b[0] >= minimum_sep
        if separated and abs(a[1] - c[1]) <= tol and b[1] > max(a[1], c[1]) + tol and len(neckline_lows) >= 2:
            neckline = float(np.mean([value for _, value in neckline_lows[-2:]]))
            if previous_close >= neckline and row.close < neckline:
                result.append(("HEAD_AND_SHOULDERS", "BEARISH", a[0], {"boundary": neckline}))
    if len(lows) >= 3:
        a, b, c = lows[-3:]
        neckline_highs = [pivot for pivot in highs if a[0] < pivot[0] < c[0]]
        separated = b[0] - a[0] >= minimum_sep and c[0] - b[0] >= minimum_sep
        if separated and abs(a[1] - c[1]) <= tol and b[1] < min(a[1], c[1]) - tol and len(neckline_highs) >= 2:
            neckline = float(np.mean([value for _, value in neckline_highs[-2:]]))
            if previous_close <= neckline and row.close > neckline:
                result.append(("INVERSE_HEAD_AND_SHOULDERS", "BULLISH", a[0], {"boundary": neckline}))

    if len(highs) >= 2 and len(lows) >= 2:
        h1, h2 = highs[-2:]
        l1, l2 = lows[-2:]
        separated = min(h2[0] - h1[0], l2[0] - l1[0]) >= minimum_sep
        if separated:
            upper, lower = float(np.mean([h1[1], h2[1]])), float(np.mean([l1[1], l2[1]]))
            if abs(h2[1] - h1[1]) <= tol and l2[1] > l1[1] + tol and previous_close <= upper < row.close:
                result.append(("ASCENDING_TRIANGLE", "BULLISH", min(h1[0], l1[0]), {"boundary": upper}))
            if abs(l2[1] - l1[1]) <= tol and h2[1] < h1[1] - tol and previous_close >= lower > row.close:
                result.append(("DESCENDING_TRIANGLE", "BEARISH", min(h1[0], l1[0]), {"boundary": lower}))
            if h2[1] < h1[1] - tol and l2[1] > l1[1] + tol:
                if previous_close <= upper < row.close:
                    result.append(("SYMMETRICAL_TRIANGLE", "BULLISH", min(h1[0], l1[0]), {"boundary": upper}))
                elif previous_close >= lower > row.close:
                    result.append(("SYMMETRICAL_TRIANGLE", "BEARISH", min(h1[0], l1[0]), {"boundary": lower}))

    pole, consolidation = 12, 6
    if offset >= pole + consolidation:
        pole_start, pole_end = offset - pole - consolidation, offset - consolidation
        move = float(group.iloc[pole_end].close) - float(group.iloc[pole_start].close)
        consolidate = group.iloc[offset - consolidation:offset]
        xs = np.arange(consolidation, dtype=float)
        high_slope = float(np.polyfit(xs, consolidate.high.to_numpy(), 1)[0])
        low_slope = float(np.polyfit(xs, consolidate.low.to_numpy(), 1)[0])
        upper, lower = float(consolidate.high.max()), float(consolidate.low.min())
        retracement = ((float(group.iloc[pole_end].close) - lower) / abs(move) if move > 0
                       else (upper - float(group.iloc[pole_end].close)) / abs(move) if move < 0 else math.inf)
        common = abs(move) >= spec["stage3"]["chart_rules"]["pole_minimum_atr"] * atr and retracement <= .50
        if common and move > 0 and previous_close <= upper < row.close:
            name = "BULLISH_PENNANT" if high_slope < 0 < low_slope else "BULLISH_FLAG" if high_slope < 0 and low_slope < 0 else None
            if name:
                result.append((name, "BULLISH", pole_start, {"boundary": upper, "pole_atr": move / atr}))
        if common and move < 0 and previous_close >= lower > row.close:
            name = "BEARISH_PENNANT" if high_slope < 0 < low_slope else "BEARISH_FLAG" if high_slope > 0 and low_slope > 0 else None
            if name:
                result.append((name, "BEARISH", pole_start, {"boundary": lower, "pole_atr": move / atr}))
    return result


def detect_charts(frame: pd.DataFrame, product: str,
                  spec: dict[str, Any]) -> tuple[list[ResearchEvent], list[OutcomeLabel]]:
    events, labels = [], []
    horizon = spec["stage3"]["outcome_horizon_bars"]["5"]
    for _, group_raw in frame.groupby(["selected_contract", "session_end_date"], sort=True):
        group = group_raw.reset_index()
        emitted: set[str] = set()
        for offset in range(len(group)):
            for pattern, direction, start_offset, extra in _chart_matches(
                    group, offset, spec["stage3"]["chart_rules"]["tolerance_atr"], spec):
                if pattern in emitted:
                    continue
                emitted.add(pattern)
                index, start_index = int(group.loc[offset, "index"]), int(group.loc[start_offset, "index"])
                event = _event(frame, index, start_index, product, 5, pattern, direction,
                               "CHART_PATTERN_CONFIRMED_BREAKOUT", spec, extra)
                events.append(event)
                labels.append(_label(frame, index, event, horizon))
    unique = {event.event_id: event for event in events}
    label_map = {label.event_id: label for label in labels}
    ordered = list(unique.values())
    return ordered, [label_map[event.event_id] for event in ordered]


def _control(frame: pd.DataFrame, event: ResearchEvent, occupied: set[int], horizon: int) -> dict[str, Any] | None:
    row = frame.loc[int(event.evidence["bar_index"])]
    available = row.volume_state != "UNKNOWN"
    candidates = frame.loc[
        (frame.clock_bin_30m == row.clock_bin_30m)
        & (frame["_prior_trend_control"] == event.evidence["prior_trend"])
        & ((frame.volume_state != "UNKNOWN") == available)
        & (frame.session_end_date != row.session_end_date)
        & (~frame.index.isin(occupied))
    ]
    if candidates.empty:
        return None
    digest = int(hashlib.sha256(event.event_id.encode()).hexdigest()[:12], 16)
    index = int(candidates.index[digest % len(candidates)])
    outcome = directional_outcome(frame, index, event.direction, horizon)
    if outcome["censored"] or outcome["directional_success"] is None:
        return None
    return {"session": str(frame.loc[index].session_end_date),
            "directional_success": float(outcome["directional_success"]),
            "signed_return_atr": float(outcome["signed_return_atr"])}


def summarize(frame: pd.DataFrame, events: list[ResearchEvent], labels: list[OutcomeLabel],
              patterns: list[str], product: str, timeframe: int, horizon: int) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    frame = frame.copy()
    frame["_prior_trend_control"] = frame.groupby(
        ["selected_contract", "session_end_date"], sort=False
    ).trend_state.shift(1)
    labels_by_id = {label.event_id: label for label in labels}
    rows = []
    for event in events:
        label = labels_by_id[event.event_id]
        if label.censored or label.continuation_success is None:
            continue
        rows.append({"event_id": event.event_id, "pattern": event.evidence["pattern"],
                     "session": event.evidence["session_end_date"], "direction": event.direction,
                     "directional_success": float(label.continuation_success),
                     "signed_return_atr": label.signed_return_atr,
                     "mfe_atr": label.maximum_favorable_excursion_atr,
                     "mae_atr": label.maximum_adverse_excursion_atr,
                     "volume_state": event.evidence["volume_state"]})
    data = pd.DataFrame(rows)
    occupied = {int(event.evidence["bar_index"]) for event in events}
    summaries, comparisons = [], []
    for pattern in patterns:
        group = data.loc[data.pattern == pattern] if not data.empty else pd.DataFrame()
        event_objects = [event for event in events if event.evidence["pattern"] == pattern
                         and (group.empty or event.event_id in set(group.event_id))]
        controls = [value for value in (_control(frame, event, occupied, horizon) for event in event_objects)
                    if value is not None]
        control = pd.DataFrame(controls)
        count = len(group)
        sessions = int(group.session.nunique()) if count else 0
        successes = int(group.directional_success.sum()) if count else 0
        summaries.append({
            "instrument": product, "timeframe": f"{timeframe}m", "pattern": pattern,
            "events": count, "sessions": sessions,
            "success_rate": round(successes / count, 6) if count else None,
            "success_rate_wilson95": wilson(successes, count),
            "mean_signed_return_atr": round(float(group.signed_return_atr.mean()), 6) if count else None,
            "mean_mfe_atr": round(float(group.mfe_atr.mean()), 6) if count else None,
            "mean_mae_atr": round(float(group.mae_atr.mean()), 6) if count else None,
            "elevated_or_exceptional_share": round(float(group.volume_state.isin(
                ["ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"]).mean()), 6) if count else None,
        })
        if count and not control.empty:
            comparison = cluster_difference(group, control, "directional_success")
        else:
            comparison = {"difference": None, "cluster_bootstrap_ci95": [None, None],
                          "bootstrap_sign_p": None}
        comparisons.append({
            "instrument": product, "timeframe": f"{timeframe}m", "pattern": pattern,
            "event_count": count, "control_count": len(control), "event_sessions": sessions,
            "control_sessions": int(control.session.nunique()) if not control.empty else 0,
            "event_success_rate": round(float(group.directional_success.mean()), 6) if count else None,
            "control_success_rate": round(float(control.directional_success.mean()), 6) if not control.empty else None,
            **comparison,
            "minimum_sample_met": bool(count >= 30 and len(control) >= 30 and sessions >= 20
                                       and not control.empty and control.session.nunique() >= 20),
        })
    return pd.DataFrame(summaries), comparisons


def run_stage3() -> dict[str, Any]:
    spec = build_stage234_spec()
    candle_events, candle_labels, candle_summaries, candle_comparisons = [], [], [], []
    chart_events, chart_labels, chart_summaries, chart_comparisons = [], [], [], []
    for product in spec["products"]:
        for timeframe in spec["stage3"]["timeframes_minutes"]:
            frame = build_feature_frame(product, timeframe)
            events, labels = detect_candles(frame, product, timeframe, spec)
            summary, comparisons = summarize(
                frame, events, labels, spec["stage3"]["candle_patterns"], product, timeframe,
                spec["stage3"]["outcome_horizon_bars"][str(timeframe)],
            )
            candle_events.extend(events); candle_labels.extend(labels)
            candle_summaries.append(summary); candle_comparisons.extend(comparisons)
        frame = build_feature_frame(product, 5)
        events, labels = detect_charts(frame, product, spec)
        summary, comparisons = summarize(
            frame, events, labels, spec["stage3"]["chart_patterns"], product, 5,
            spec["stage3"]["outcome_horizon_bars"]["5"],
        )
        chart_events.extend(events); chart_labels.extend(labels)
        chart_summaries.append(summary); chart_comparisons.extend(comparisons)
    apply_holm(candle_comparisons); apply_holm(chart_comparisons)
    CANDLE_ROOT.mkdir(parents=True, exist_ok=True); CHART_ROOT.mkdir(parents=True, exist_ok=True)
    write_jsonl(CANDLE_ROOT / "events.jsonl.gz", [event.to_dict() for event in candle_events])
    write_jsonl(CANDLE_ROOT / "outcome_labels.jsonl.gz", [label.to_dict() for label in candle_labels])
    pd.concat(candle_summaries, ignore_index=True).to_csv(CANDLE_ROOT / "summary.csv", index=False)
    pd.DataFrame(candle_comparisons).to_csv(CANDLE_ROOT / "matched_comparisons.csv", index=False)
    write_jsonl(CHART_ROOT / "events.jsonl.gz", [event.to_dict() for event in chart_events])
    write_jsonl(CHART_ROOT / "outcome_labels.jsonl.gz", [label.to_dict() for label in chart_labels])
    pd.concat(chart_summaries, ignore_index=True).to_csv(CHART_ROOT / "summary.csv", index=False)
    pd.DataFrame(chart_comparisons).to_csv(CHART_ROOT / "matched_comparisons.csv", index=False)
    result = {
        "schema_version": "advanced_price_action_stage3_results_v1", "spec_sha256": spec["spec_sha256"],
        "candlesticks": {"events": len(candle_events), "labels": len(candle_labels),
                         "comparisons": len(candle_comparisons),
                         "robust_associations": sum(row["survives_holm_and_sample_gate"] for row in candle_comparisons)},
        "chart_patterns": {"events": len(chart_events), "labels": len(chart_labels),
                           "comparisons": len(chart_comparisons),
                           "robust_associations": sum(row["survives_holm_and_sample_gate"] for row in chart_comparisons)},
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    write_json(REPORT_ROOT / "stage3_results.json", result)
    return result


if __name__ == "__main__":
    print(json.dumps(run_stage3(), indent=2, sort_keys=True))
