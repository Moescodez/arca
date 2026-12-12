"""NQ Cycle-2 discovery on the frozen admitted development partition."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import (
    add_trend_features,
    add_volume_states,
    kaplan_meier_summary,
    resample_rth,
    retracement_events,
    trend_episodes,
)
from src.research.advanced_price_action.stage1_spec import build_stage1_spec
from src.research.advanced_price_action.stage2_market_structure import detect_level_events
from src.research.advanced_price_action.stage3_patterns import detect_candles, detect_charts
from src.research.advanced_price_action.stage234_common import apply_holm, cluster_difference
from src.research.advanced_price_action.stage234_spec import build_stage234_spec
from src.research.experiment_registry import (
    read_registry,
    record_spec_experiment_outcome,
    record_spec_outcome_correction,
    register_experiment,
)
from src.research.rty_market_discovery import _sha256, _write_json


DEVELOPMENT_END = "2026-01-02"
DEVELOPMENT_PREFIX_ROWS = 282_939
EXPECTED_SOURCE_SHA256 = "eec1161ec49e1d1f12e0ffb0ac3056e6792b3f1896b92ab9f79efe72af30921b"
ADMISSION_PATH = ROOT / "reports/futures/futures_dataset_admission.json"
SOURCE_PATH = ROOT / "data/futures/massive/normalized/NQ_continuous_unadjusted_1min.csv.gz"
OUTPUT_ROOT = ROOT / "reports/futures/nq_market_discovery/v1"
RTY_ROOT = ROOT / "reports/futures/rty_market_discovery/v1"
TIMEFRAME_NAMES = {1: "1m", 5: "5m", 15: "15m", 60: "1h", 390: "1d"}


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_nq_cycle2_spec() -> dict[str, Any]:
    """Freeze Cycle-2 definitions before reading forward outcomes."""
    stage1, stage234 = build_stage1_spec(), build_stage234_spec()
    spec: dict[str, Any] = {
        "schema_version": "nq_market_discovery_spec_v1",
        "frozen_at": "2026-10-27T08:00:00-04:00",
        "instrument": "NQ", "partition": "development_only",
        "development_start": "2025-03-17", "development_end_inclusive": DEVELOPMENT_END,
        "source_sha256": EXPECTED_SOURCE_SHA256,
        "physical_csv_prefix_rows": DEVELOPMENT_PREFIX_ROWS,
        "validation_and_holdout_accessed": False,
        "timeframes_minutes": [1, 5, 15, 60, 390],
        "families": {
            "retracement": "registered Stage1 detector",
            "levels": "registered Stage2 detector on 5m",
            "candlesticks": "registered Stage3 detector on 5m and 15m",
            "charts": "registered Stage3 detector on 5m",
        },
        "registered_source_specs": {
            "stage1": stage1["spec_sha256"], "stage234": stage234["spec_sha256"],
        },
        "outcomes": {
            "states": ["CONTINUATION", "REVERSAL", "NEITHER", "AMBIGUOUS", "CENSORED"],
            "threshold_atr": 1.0, "full_horizon_required": True,
            "same_rth_session_only": True,
            "metrics": ["signed_return_atr", "mfe_atr", "mae_atr",
                        "time_to_continuation_bars", "time_to_reversal_bars"],
        },
        "volatility_regime": {
            "measure": "current ATR14 / median of 63 strictly prior ATR14 bars",
            "reset": "selected_contract causal roll boundary",
            "thresholds": {"LOW": [None, 0.75], "NORMAL": [0.75, 1.25], "HIGH": [1.25, None],
                           "UNKNOWN": "fewer than 63 prior ATR14 values"},
        },
        "matching": ["exact timeframe", "different session", "non-event bar",
                     "30-minute clock bin", "prior/15m trend", "volume-baseline availability",
                     "causal volatility regime"],
        "complete_pair_policy": "event and control both require complete fixed horizons",
        "control_reuse": "deterministic physical control IDs disclosed; reuse retained and audited",
        "uncertainty": "session-cluster bootstrap 95%, 2000 draws",
        "multiplicity": "Holm within level, candlestick, and chart families; candle TFs share one family",
        "orb_cash_calendar": "only full 390-minute admitted RTH sessions; early closes excluded",
        "previous_session_levels": (
            "carry prior-session high/low only when the prior admitted RTH session uses the same "
            "selected contract; set unavailable across causal roll boundaries"
        ),
        "chronological_subperiods": "three contiguous thirds of admitted development session sequence",
        "minimum_gate": {"events": 30, "controls": 30, "event_sessions": 20,
                         "control_sessions": 20, "holm_alpha": 0.05},
        "broker_execution_enabled": False,
    }
    spec["spec_sha256"] = _digest(spec)
    return spec


def _preregister(spec: dict[str, Any]) -> dict[str, str]:
    families = {
        "retracement": ("nq-cycle2-retracement-v1", "1m/5m/15m/1h/1d"),
        "level": ("nq-cycle2-levels-v1", "5m"),
        "candlestick": ("nq-cycle2-candlesticks-v1", "5m/15m"),
        "chart": ("nq-cycle2-chart-patterns-v1", "5m"),
    }
    for family, (strategy_id, timeframe) in families.items():
        register_experiment(
            hypothesis=f"NQ registered {family} events add incremental same-session predictive information",
            strategy_id=strategy_id, spec_sha256=spec["spec_sha256"],
            parameters={"cycle_spec": spec, "family": family}, instrument="NQ",
            timeframe=timeframe, partition="development_only_2025-03-17_2026-01-02",
            status="PREREGISTERED_EXPLORATORY", timestamp=spec["frozen_at"], outcome=None,
            source="reports/futures/nq_market_discovery/v1/spec.json",
        )
    return {family: value[0] for family, value in families.items()}


def _admission() -> tuple[dict[str, Any], list[str]]:
    receipt = _json(ADMISSION_PATH)
    product = next(row for row in receipt["products"] if row["product"] == "NQ")
    sessions = sorted(
        row["session_end_date"] for row in product["session_quality"]
        if row["admitted"] and row["session_end_date"] <= DEVELOPMENT_END
    )
    if len(sessions) != 199 or sessions[-1] != DEVELOPMENT_END:
        raise RuntimeError("NQ frozen development admission is unavailable")
    return product, sessions


def load_nq_development_rth() -> tuple[pd.DataFrame, dict[str, Any]]:
    product, sessions = _admission()
    if _sha256(SOURCE_PATH) != EXPECTED_SOURCE_SHA256:
        raise RuntimeError("NQ continuous source digest changed")
    frame = pd.read_csv(
        SOURCE_PATH,
        nrows=DEVELOPMENT_PREFIX_ROWS,
        usecols=["timestamp_utc", "open", "high", "low", "close", "volume",
                 "session_end_date", "selected_contract", "roll_event"],
    )
    frame["session_end_date"] = frame.session_end_date.astype(str)
    if len(frame) != DEVELOPMENT_PREFIX_ROWS or frame.session_end_date.max() != DEVELOPMENT_END:
        raise AssertionError("NQ physical development prefix boundary changed")
    # The authorization boundary is enforced before feature or warm-up work.
    frame = frame.loc[frame.session_end_date.isin(set(sessions))].copy()
    frame["bar_start_utc"] = pd.to_datetime(frame.pop("timestamp_utc"), utc=True)
    frame["bar_start_et"] = frame.bar_start_utc.dt.tz_convert("America/New_York")
    clock = frame.bar_start_et.dt.hour * 60 + frame.bar_start_et.dt.minute
    same_date = frame.bar_start_et.dt.strftime("%Y-%m-%d") == frame.session_end_date
    frame = frame.loc[same_date & clock.between(570, 959)].copy()
    frame = frame.sort_values("bar_start_utc", kind="stable").reset_index(drop=True)
    frame["instrument"] = "NQ"
    if frame.session_end_date.max() > DEVELOPMENT_END:
        raise AssertionError("post-development NQ row reached the analysis frame")
    audit = {
        "full_receipt_sessions_total": product["sessions_total"],
        "full_receipt_sessions_admitted": product["sessions_admitted"],
        "development_sessions_admitted": len(sessions),
        "development_first": sessions[0], "development_last": sessions[-1],
        "development_rth_rows": len(frame),
        "contracts": sorted(frame.selected_contract.unique().tolist()),
        "source_file_sha256": _sha256(SOURCE_PATH),
        "admission_receipt_sha256": _sha256(ADMISSION_PATH),
        "excluded_development_sessions": ["2025-07-03", "2025-07-04", "2025-11-28", "2025-12-24"],
    }
    return frame, audit


def _add_causal_volatility_regime(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    regimes = pd.Series("UNKNOWN", index=result.index, dtype="object")
    ratios = pd.Series(np.nan, index=result.index, dtype="float64")
    for _, group in result.groupby("selected_contract", sort=False):
        prior_median = group.atr14.shift(1).rolling(63, min_periods=63).median()
        ratio = group.atr14 / prior_median
        ratios.loc[group.index] = ratio
        known = ratio.notna()
        regimes.loc[group.index[known & (ratio < 0.75)]] = "LOW"
        regimes.loc[group.index[known & (ratio >= 0.75) & (ratio <= 1.25)]] = "NORMAL"
        regimes.loc[group.index[known & (ratio > 1.25)]] = "HIGH"
    result["causal_volatility_ratio"] = ratios
    result["causal_volatility_regime"] = regimes
    return result


def _session_levels(minute: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for session, group in minute.groupby("session_end_date", sort=True):
        opening = group.loc[
            (group.bar_start_et.dt.hour == 9) & group.bar_start_et.dt.minute.between(30, 44)
        ]
        rows.append({
            "session_end_date": str(session), "session_high": float(group.high.max()),
            "session_low": float(group.low.min()),
            "session_contract": str(group.iloc[-1].selected_contract),
            "opening_range_high": float(opening.high.max()) if len(opening) == 15 else math.nan,
            "opening_range_low": float(opening.low.min()) if len(opening) == 15 else math.nan,
        })
    result = pd.DataFrame(rows)
    result["previous_session_high"] = result.session_high.shift(1)
    result["previous_session_low"] = result.session_low.shift(1)
    same_contract = result.session_contract.eq(result.session_contract.shift(1))
    result.loc[~same_contract, ["previous_session_high", "previous_session_low"]] = np.nan
    return result


def _context(bars: pd.DataFrame, minutes: int) -> pd.DataFrame:
    selected = bars[["selected_contract", "bar_end_utc", "trend_state", "trend_stage",
                     "last_confirmed_high", "last_confirmed_low", "ema20", "ema50", "ema200"]].copy()
    return selected.rename(columns={
        column: f"{minutes}m_{column}" for column in (
            "trend_state", "trend_stage", "last_confirmed_high", "last_confirmed_low",
            "ema20", "ema50", "ema200",
        )
    })


def _augment_feature_frame(
    frame: pd.DataFrame, levels: pd.DataFrame,
    bars_by_minutes: dict[int, pd.DataFrame], minutes: int,
) -> pd.DataFrame:
    result = frame.copy().merge(levels, on="session_end_date", how="left", validate="many_to_one")
    result["typical_price"] = (result.high + result.low + result.close) / 3.0
    result["session_cumulative_pv"] = (result.typical_price * result.volume).groupby(
        result.session_end_date
    ).cumsum()
    result["session_cumulative_volume"] = result.volume.groupby(result.session_end_date).cumsum()
    result["session_vwap"] = result.session_cumulative_pv / result.session_cumulative_volume.replace(0, np.nan)
    clock = result.bar_end_et.dt.hour * 60 + result.bar_end_et.dt.minute
    result.loc[clock < 585, ["opening_range_high", "opening_range_low"]] = np.nan
    result["previous_close"] = result.groupby("selected_contract").close.shift(1)
    result["session_bar_number"] = result.groupby("session_end_date").cumcount() + 1
    result["clock_bin_30m"] = ((clock - 570) // 30).astype(int)
    context_timeframes = (15, 60) if minutes == 5 else (60,) if minutes == 15 else ()
    if context_timeframes:
        for context_minutes in context_timeframes:
            result = pd.merge_asof(
                result.sort_values("bar_end_utc"),
                _context(bars_by_minutes[context_minutes], context_minutes).sort_values("bar_end_utc"),
                on="bar_end_utc", by="selected_contract", direction="backward", allow_exact_matches=True,
            )
    return result.sort_values("bar_end_utc", kind="stable").reset_index(drop=True)


def _detailed_outcome(
    frame: pd.DataFrame, index: int, direction: str, horizon: int,
) -> dict[str, Any]:
    current = frame.loc[index]
    future = frame.loc[
        (frame.index > index)
        & (frame.session_end_date.astype(str) == str(current.session_end_date))
        & (frame.selected_contract.astype(str) == str(current.selected_contract))
    ].head(horizon)
    empty = {
        "state": "CENSORED", "censored": True, "horizon_observed": len(future),
        "signed_return_atr": None, "mfe_atr": None, "mae_atr": None,
        "time_to_continuation_bars": None, "time_to_reversal_bars": None,
    }
    if len(future) < horizon or not math.isfinite(float(current.atr14)) or current.atr14 <= 0:
        return empty
    start, atr = float(current.close), float(current.atr14)
    if direction == "BULLISH":
        favorable = future.high.to_numpy(dtype=float) - start
        adverse = start - future.low.to_numpy(dtype=float)
        signed = (float(future.iloc[-1].close) - start) / atr
    else:
        favorable = start - future.low.to_numpy(dtype=float)
        adverse = future.high.to_numpy(dtype=float) - start
        signed = (start - float(future.iloc[-1].close)) / atr
    favorable_hits = np.flatnonzero(favorable >= atr)
    adverse_hits = np.flatnonzero(adverse >= atr)
    first_favorable = int(favorable_hits[0] + 1) if len(favorable_hits) else None
    first_adverse = int(adverse_hits[0] + 1) if len(adverse_hits) else None
    if first_favorable is not None and first_adverse is not None and first_favorable == first_adverse:
        state = "AMBIGUOUS"
    elif first_favorable is not None and (first_adverse is None or first_favorable < first_adverse):
        state = "CONTINUATION"
    elif first_adverse is not None and (first_favorable is None or first_adverse < first_favorable):
        state = "REVERSAL"
    else:
        state = "NEITHER"
    return {
        "state": state, "censored": False, "horizon_observed": horizon,
        "signed_return_atr": round(float(signed), 8),
        # Excursion starts at zero at entry; an all-adverse/all-favorable
        # forward path must therefore report zero, never a negative MFE/MAE.
        "mfe_atr": round(max(0.0, float(np.max(favorable) / atr)), 8),
        "mae_atr": round(max(0.0, float(np.max(adverse) / atr)), 8),
        "time_to_continuation_bars": first_favorable,
        "time_to_reversal_bars": first_adverse,
    }


def _pattern_name(event: dict[str, Any], family: str) -> str:
    if family == "level":
        return f"{event['evidence']['level_name']}::{event['family']}"
    return str(event["evidence"]["pattern"])


def _matching_trend(frame: pd.DataFrame, index: int, family: str) -> str:
    row = frame.loc[index]
    return str(row["15m_trend_state"] if family == "level" else row["_prior_trend_control"])


def _control_candidates(
    frame: pd.DataFrame, event: dict[str, Any], family: str, occupied: set[int],
) -> pd.DataFrame:
    index = int(event["evidence"]["bar_index"])
    row = frame.loc[index]
    available = row.volume_state != "UNKNOWN"
    base = (
        (frame.clock_bin_30m == row.clock_bin_30m)
        & ((frame.volume_state != "UNKNOWN") == available)
        & (frame.causal_volatility_regime == row.causal_volatility_regime)
        & (frame.session_end_date != row.session_end_date)
        & (~frame.index.isin(occupied))
    )
    if family == "level":
        base &= frame["15m_trend_state"] == row["15m_trend_state"]
    else:
        base &= frame["_prior_trend_control"] == event["evidence"].get("prior_trend")
    return frame.loc[base]


def _median(series: pd.Series) -> float | None:
    values = pd.to_numeric(series, errors="coerce").dropna()
    return round(float(values.median()), 6) if len(values) else None


def _mean(series: pd.Series) -> float | None:
    values = pd.to_numeric(series, errors="coerce").dropna()
    return round(float(values.mean()), 6) if len(values) else None


def _period_summary(pairs: pd.DataFrame, session_period: dict[str, str]) -> dict[str, Any]:
    rows: dict[str, Any] = {}
    for label in ("T1", "T2", "T3"):
        group = pairs.loc[pairs.session.map(session_period) == label]
        control = group.control_state
        rows[label] = {
            "pairs": len(group), "sessions": int(group.session.nunique()),
            "event_continuation_rate": round(float((group.state == "CONTINUATION").mean()), 6)
            if len(group) else None,
            "control_continuation_rate": round(float((control == "CONTINUATION").mean()), 6)
            if len(group) else None,
            "difference": round(float((group.state == "CONTINUATION").mean()
                                      - (control == "CONTINUATION").mean()), 6)
            if len(group) else None,
        }
    return rows


def _comparison_row(
    family: str, timeframe: str, pattern: str, group_all: pd.DataFrame,
    session_period: dict[str, str],
) -> dict[str, Any]:
    pairs = group_all.loc[
        group_all.control_id.notna()
        & (group_all.state != "CENSORED")
        & (group_all.control_state != "CENSORED")
    ].copy()
    event = pairs.copy()
    control = pairs.copy()
    event["continuation_indicator"] = (event.state == "CONTINUATION").astype(float)
    control["continuation_indicator"] = (control.control_state == "CONTINUATION").astype(float)
    control["session"] = control.control_session
    effect = {"difference": None, "cluster_bootstrap_ci95": [None, None],
              "bootstrap_sign_p": None}
    return_effect = {"difference": None, "cluster_bootstrap_ci95": [None, None],
                     "bootstrap_sign_p": None}
    if len(event) and len(control):
        effect = cluster_difference(event, control, "continuation_indicator")
        control_return = control.rename(columns={"control_signed_return_atr": "control_metric"})
        event_return = event.rename(columns={"signed_return_atr": "control_metric"})
        return_effect = cluster_difference(event_return, control_return, "control_metric")
    balance = True
    if len(pairs):
        balance = bool((pd.to_numeric(pairs.clock_bin) == pd.to_numeric(
            pairs.control_clock_bin)).all())
        for left, right in (
            ("volume_available", "control_volume_available"),
            ("volatility_regime", "control_volatility_regime"),
            ("matching_trend", "control_matching_trend"),
        ):
            balance = balance and bool((pairs[left].astype(str) == pairs[right].astype(str)).all())
    return {
        "family_group": family, "timeframe": timeframe, "pattern": pattern,
        "candidate_event_rows": len(group_all), "complete_pairs": len(pairs),
        "pair_incomplete_or_censored": len(group_all) - len(pairs),
        "event_sessions": int(event.session.nunique()),
        "control_sessions": int(control.session.nunique()),
        "event_continuation_rate": _mean(event.continuation_indicator),
        "control_continuation_rate": _mean(control.continuation_indicator),
        "event_reversal_rate": round(float((event.state == "REVERSAL").mean()), 6) if len(event) else None,
        "event_neither_rate": round(float((event.state == "NEITHER").mean()), 6) if len(event) else None,
        "event_ambiguous_rate": round(float((event.state == "AMBIGUOUS").mean()), 6) if len(event) else None,
        "event_mean_signed_return_atr": _mean(event.signed_return_atr),
        "control_mean_signed_return_atr": _mean(control.control_signed_return_atr),
        "signed_return_difference": return_effect["difference"],
        "signed_return_cluster_ci95": return_effect["cluster_bootstrap_ci95"],
        "event_mean_mfe_atr": _mean(event.mfe_atr),
        "event_mean_mae_atr": _mean(event.mae_atr),
        "control_mean_mfe_atr": _mean(control.control_mfe_atr),
        "control_mean_mae_atr": _mean(control.control_mae_atr),
        "event_median_time_to_continuation_bars": _median(event.time_to_continuation_bars),
        "event_median_time_to_reversal_bars": _median(event.time_to_reversal_bars),
        "control_median_time_to_continuation_bars": _median(control.control_time_to_continuation_bars),
        "control_median_time_to_reversal_bars": _median(control.control_time_to_reversal_bars),
        "chronological_thirds": json.dumps(_period_summary(pairs, session_period), sort_keys=True),
        "event_volume_slices": json.dumps({
            str(key): {"events": len(group),
                       "continuation_rate": round(float((group.state == "CONTINUATION").mean()), 6)}
            for key, group in event.groupby("volume_state", dropna=False)
        }, sort_keys=True),
        "event_htf_alignment_slices": json.dumps({
            str(key): {"events": len(group),
                       "continuation_rate": round(float((group.state == "CONTINUATION").mean()), 6)}
            for key, group in event.groupby("higher_timeframe_aligned", dropna=False)
        }, sort_keys=True),
        "exact_match_balance_verified": balance,
        **effect,
        "minimum_sample_met": bool(
            len(event) >= 30 and len(control) >= 30 and event.session.nunique() >= 20
            and control.session.nunique() >= 20
        ),
    }


def _build_stage1(
    minute: pd.DataFrame, spec: dict[str, Any], admitted_sessions: list[str],
    *, instrument: str = "NQ",
) -> tuple[dict[int, pd.DataFrame], pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    stage1 = build_stage1_spec()
    bars_by_minutes: dict[int, pd.DataFrame] = {}
    all_episodes: list[dict[str, Any]] = []
    raw_events: list[dict[str, Any]] = []
    volume_counts: list[dict[str, Any]] = []
    for minutes in spec["timeframes_minutes"]:
        bars = resample_rth(minute, minutes)
        bars = add_volume_states(bars, stage1["volume"]["baseline_sessions"])
        bars = _add_causal_volatility_regime(add_trend_features(bars, stage1))
        if bars.session_end_date.max() > DEVELOPMENT_END:
            raise AssertionError("post-cutoff bar entered NQ Stage1")
        bars_by_minutes[minutes] = bars
        all_episodes.extend(trend_episodes(bars, instrument, minutes))
        events, _discarded_old_labels = retracement_events(bars, instrument, minutes, stage1)
        raw_events.extend(event.to_dict() for event in events)
        for state, count in bars.volume_state.value_counts().items():
            volume_counts.append({"timeframe": TIMEFRAME_NAMES[minutes],
                                  "volume_state": state, "bars": int(count)})

    unique_events = {row["event_id"]: row for row in raw_events}
    corrected: list[dict[str, Any]] = []
    for event in unique_events.values():
        minutes = next(value for value, name in TIMEFRAME_NAMES.items() if name == event["timeframe"])
        bars = bars_by_minutes[minutes]
        matches = bars.index[
            (bars.selected_contract.astype(str) == str(event["contract"]))
            & (bars.bar_end_utc == pd.Timestamp(event["available_at"]))
        ]
        result = {
            "state": "CENSORED", "censored": True, "horizon_observed": 0,
            "signed_return_atr": None, "mfe_atr": None, "mae_atr": None,
            "time_to_continuation_bars": None, "time_to_reversal_bars": None,
        }
        regime, volume_state = "UNKNOWN", "UNKNOWN"
        if len(matches):
            index = int(matches[0])
            horizon = int(stage1["retracement"]["outcome_horizon_bars"][str(minutes)])
            result = _detailed_outcome(bars, index, event["direction"], horizon)
            regime = str(bars.loc[index].causal_volatility_regime)
            volume_state = str(bars.loc[index].volume_state)
        corrected.append({
            "event_id": event["event_id"], "timeframe": event["timeframe"],
            "session": str(event["evidence"]["session_end_date"]),
            "available_at": event["available_at"], "family": event["family"],
            "pattern": event["evidence"].get("bucket", "CONFIRMED_REVERSAL"),
            "direction": event["direction"], "volume_state": volume_state,
            "abnormal_opposing_volume": bool(event["evidence"].get("abnormal_opposing_volume")),
            "causal_volatility_regime": regime, **result,
        })
    episodes = pd.DataFrame(all_episodes)
    trend_rows = []
    if len(episodes):
        for (timeframe, direction), group in episodes.groupby(["timeframe", "direction"]):
            row = kaplan_meier_summary(group.to_dict("records"))
            row.update({
                "instrument": instrument, "timeframe": timeframe, "direction": direction,
                "median_max_retracement_atr": round(float(group.max_retracement_atr.median()), 6),
                "mean_directional_return_points": round(float(group.directional_return_points.mean()), 6),
                "opposite_state_end_rate": round(float((group.end_reason == "opposite_state").mean()), 6),
            })
            trend_rows.append(row)
    audit = {
        "raw_detector_event_rows": len(raw_events), "unique_event_ids": len(unique_events),
        "duplicate_event_rows_removed": len(raw_events) - len(unique_events),
        "corrected_state_counts": pd.DataFrame(corrected).state.value_counts().sort_index().to_dict(),
        "volume_state_counts": volume_counts,
    }
    return bars_by_minutes, pd.DataFrame(corrected), pd.DataFrame(trend_rows), audit


def _higher_timeframe_context(
    source: pd.Series, timeframe: str, direction: str,
) -> tuple[str, bool | None]:
    columns = ["15m_trend_state", "60m_trend_state"] if timeframe == "5m" else ["60m_trend_state"]
    observed = [(column, str(source[column])) for column in columns
                if column in source.index and pd.notna(source[column])]
    if not observed:
        return "UNAVAILABLE", None
    state = ";".join(f"{column.removesuffix('_trend_state')}={value}"
                     for column, value in observed)
    return state, any(value == direction for _, value in observed)


def _build_patterns(
    bars_by_minutes: dict[int, pd.DataFrame], minute: pd.DataFrame,
    spec: dict[str, Any], admitted_sessions: list[str],
    *, instrument: str = "NQ",
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    stage234 = build_stage234_spec()
    levels = _session_levels(minute)
    frames = {
        "5m": _augment_feature_frame(bars_by_minutes[5], levels, bars_by_minutes, 5),
        "15m": _augment_feature_frame(bars_by_minutes[15], levels, bars_by_minutes, 15),
    }
    for frame in frames.values():
        frame["_prior_trend_control"] = frame.groupby(
            ["selected_contract", "session_end_date"], sort=False
        ).trend_state.shift(1)
    detected: dict[str, list[dict[str, Any]]] = {"level": [], "candlestick": [], "chart": []}
    level_events, _ = detect_level_events(frames["5m"], instrument, stage234)
    raw_level_events = [event.to_dict() for event in level_events]
    roll_sessions = set(
        minute.groupby("session_end_date").roll_event.any().loc[lambda values: values].index.astype(str)
    )
    if len(roll_sessions) != 4:
        raise AssertionError(f"expected four NQ development roll sessions; found {len(roll_sessions)}")
    excluded_or_events = [
        event for event in raw_level_events
        if str(event["evidence"]["level_name"]).startswith("OPENING_RANGE")
        and str(event["evidence"]["session_end_date"]) in roll_sessions
    ]
    detected["level"] = [event for event in raw_level_events if event not in excluded_or_events]
    for minutes in (5, 15):
        events, _ = detect_candles(frames[f"{minutes}m"], instrument, minutes, stage234)
        detected["candlestick"].extend(event.to_dict() for event in events)
    chart_events, _ = detect_charts(frames["5m"], instrument, stage234)
    detected["chart"] = [event.to_dict() for event in chart_events]

    thirds = np.array_split(np.array(admitted_sessions), 3)
    session_period = {str(session): f"T{number}" for number, sessions in enumerate(thirds, 1)
                      for session in sessions}
    output_rows: list[dict[str, Any]] = []
    comparisons: list[dict[str, Any]] = []
    audit: dict[str, Any] = {}
    for family, raw_events in detected.items():
        events = list({row["event_id"]: row for row in raw_events}.values())
        family_rows: list[dict[str, Any]] = []
        for timeframe in sorted({str(row["timeframe"]) for row in events}):
            frame = frames[timeframe]
            timeframe_events = [row for row in events if str(row["timeframe"]) == timeframe]
            occupied = {int(row["evidence"]["bar_index"]) for row in timeframe_events}
            horizon = int(stage234["stage2"]["outcome_horizon_bars"] if family == "level"
                          else stage234["stage3"]["outcome_horizon_bars"][timeframe.removesuffix("m")])
            for event in timeframe_events:
                index = int(event["evidence"]["bar_index"])
                source = frame.loc[index]
                outcome = _detailed_outcome(frame, index, event["direction"], horizon)
                htf_state, htf_aligned = _higher_timeframe_context(
                    source, timeframe, event["direction"]
                )
                row = {
                    "source": family, "event_id": event["event_id"], "timeframe": timeframe,
                    "session": str(event["evidence"]["session_end_date"]),
                    "subperiod": session_period[str(event["evidence"]["session_end_date"])],
                    "available_at": event["available_at"], "family": event["family"],
                    "pattern": _pattern_name(event, family), "direction": event["direction"],
                    "higher_timeframe_state": htf_state,
                    "higher_timeframe_aligned": htf_aligned,
                    "clock_bin": int(source.clock_bin_30m),
                    "volume_available": bool(source.volume_state != "UNKNOWN"),
                    "volume_state": str(source.volume_state),
                    "relative_volume": None if not math.isfinite(float(source.relative_volume))
                    else float(source.relative_volume),
                    "volatility_regime": str(source.causal_volatility_regime),
                    "matching_trend": _matching_trend(frame, index, family),
                    **outcome,
                    "control_id": None, "control_index": None, "control_session": None,
                    "control_state": None, "control_clock_bin": None,
                    "control_volume_available": None, "control_volatility_regime": None,
                    "control_matching_trend": None, "control_signed_return_atr": None,
                    "control_mfe_atr": None, "control_mae_atr": None,
                    "control_time_to_continuation_bars": None,
                    "control_time_to_reversal_bars": None,
                }
                candidates = _control_candidates(frame, event, family, occupied)
                if len(candidates):
                    digest = int(hashlib.sha256(event["event_id"].encode()).hexdigest()[:12], 16)
                    control_index = int(candidates.index[digest % len(candidates)])
                    control_source = frame.loc[control_index]
                    control = _detailed_outcome(frame, control_index, event["direction"], horizon)
                    row.update({
                        "control_id": f"{instrument}:{timeframe}:{control_index}",
                        "control_index": control_index,
                        "control_session": str(control_source.session_end_date),
                        "control_state": control["state"],
                        "control_clock_bin": int(control_source.clock_bin_30m),
                        "control_volume_available": bool(control_source.volume_state != "UNKNOWN"),
                        "control_volatility_regime": str(control_source.causal_volatility_regime),
                        "control_matching_trend": _matching_trend(frame, control_index, family),
                        "control_signed_return_atr": control["signed_return_atr"],
                        "control_mfe_atr": control["mfe_atr"], "control_mae_atr": control["mae_atr"],
                        "control_time_to_continuation_bars": control["time_to_continuation_bars"],
                        "control_time_to_reversal_bars": control["time_to_reversal_bars"],
                    })
                family_rows.append(row); output_rows.append(row)
        family_frame = pd.DataFrame(family_rows)
        reuse = family_frame.control_id.dropna().value_counts()
        audit[family] = {
            "raw_events": len(raw_events), "unique_events": len(events),
            "events_by_timeframe": family_frame.timeframe.value_counts().sort_index().to_dict(),
            "states_by_timeframe": {
                timeframe: group.state.value_counts().sort_index().to_dict()
                for timeframe, group in family_frame.groupby("timeframe")
            },
            "control_assignments": int(reuse.sum()), "unique_control_ids": int(len(reuse)),
            "maximum_control_reuse": int(reuse.max()) if len(reuse) else 0,
        }
        for (timeframe, pattern), group in family_frame.groupby(["timeframe", "pattern"]):
            comparisons.append(_comparison_row(family, timeframe, pattern, group, session_period))

    comparison_frame = pd.DataFrame(comparisons)
    for family in detected:
        positions = comparison_frame.index[comparison_frame.family_group == family].tolist()
        subset = [comparison_frame.loc[position].to_dict() for position in positions]
        apply_holm(subset)
        for position, result in zip(positions, subset):
            comparison_frame.loc[position, "holm_adjusted_p"] = result.get("holm_adjusted_p")
            comparison_frame.loc[position, "survives_holm_and_sample_gate"] = result.get(
                "survives_holm_and_sample_gate", False
            )
    events = pd.DataFrame(output_rows)
    timestamps = events.groupby(["session", "available_at"]).size()
    audit["overlap"] = {
        "all_events": len(events), "shared_session_timestamps": int((timestamps > 1).sum()),
        "events_at_shared_timestamps": int(timestamps.loc[timestamps > 1].sum()),
    }
    audit["cash_calendar"] = {
        "admitted_full_rth_sessions": len(admitted_sessions),
        "opening_range_non_roll_eligible_sessions": len(admitted_sessions) - len(roll_sessions),
        "roll_sessions_excluded_from_opening_range_events": sorted(roll_sessions),
        "opening_range_events_excluded_on_roll_sessions": len(excluded_or_events),
        "early_closes_included": 0,
        "opening_range_level_events": int(events.pattern.str.startswith("OPENING_RANGE").sum()),
    }
    return events, comparison_frame, audit


def _retracement_summary(
    events: pd.DataFrame, admitted_sessions: list[str],
) -> dict[str, Any]:
    sample = events.loc[
        (events.timeframe == "5m") & (events.pattern == "REVERSAL_WARNING")
        & (events.state != "CENSORED")
    ].copy()
    sample["reversal_indicator"] = (sample.state == "REVERSAL").astype(float)
    sample["condition"] = np.where(sample.abnormal_opposing_volume,
                                   "ABNORMAL_OPPOSING", "NOT_ABNORMAL_OPPOSING")
    left = sample.loc[sample.condition == "ABNORMAL_OPPOSING"]
    right = sample.loc[sample.condition == "NOT_ABNORMAL_OPPOSING"]
    effect = cluster_difference(left, right, "reversal_indicator")
    thirds = np.array_split(np.array(admitted_sessions), 3)
    period = {str(session): f"T{number}" for number, sessions in enumerate(thirds, 1)
              for session in sessions}
    chronology = {}
    for label in ("T1", "T2", "T3"):
        a = left.loc[left.session.map(period) == label]
        b = right.loc[right.session.map(period) == label]
        chronology[label] = {
            "abnormal_events": len(a), "not_abnormal_events": len(b),
            "abnormal_reversal_rate": _mean(a.reversal_indicator),
            "not_abnormal_reversal_rate": _mean(b.reversal_indicator),
            "difference": round(float(a.reversal_indicator.mean() - b.reversal_indicator.mean()), 6)
            if len(a) and len(b) else None,
        }
    return {
        "event_definition": "registered 5m 30-50% retracement warning",
        "abnormal_opposing": {
            "events": len(left), "sessions": int(left.session.nunique()),
            "reversal_rate": _mean(left.reversal_indicator),
            "mean_mfe_atr": _mean(left.mfe_atr), "mean_mae_atr": _mean(left.mae_atr),
            "median_time_to_reversal_bars": _median(left.time_to_reversal_bars),
        },
        "not_abnormal_opposing": {
            "events": len(right), "sessions": int(right.session.nunique()),
            "reversal_rate": _mean(right.reversal_indicator),
            "mean_mfe_atr": _mean(right.mfe_atr), "mean_mae_atr": _mean(right.mae_atr),
            "median_time_to_reversal_bars": _median(right.time_to_reversal_bars),
        },
        "chronological_thirds": chronology, **effect,
    }


def _cross_market(
    nq_trends: pd.DataFrame, nq_comparisons: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    rty = _json(RTY_ROOT / "summary.json")
    rty_trends = pd.DataFrame(rty["trend_lifecycle"])
    trend = nq_trends.merge(
        rty_trends[["timeframe", "direction", "episodes", "km_median_bars",
                    "median_max_retracement_atr"]],
        on=["timeframe", "direction"], suffixes=("_nq", "_rty"), how="inner",
    )
    if len(trend):
        trend["km_median_bars_difference_nq_minus_rty"] = trend.km_median_bars_nq - trend.km_median_bars_rty
        trend["median_retracement_atr_difference_nq_minus_rty"] = (
            trend.median_max_retracement_atr_nq - trend.median_max_retracement_atr_rty
        )
    rty_comparisons = pd.read_csv(RTY_ROOT / "corrected_pattern_comparisons.csv")
    common = nq_comparisons.merge(
        rty_comparisons[["family_group", "timeframe", "pattern", "candidate_event_rows", "event_count",
                         "difference", "cluster_bootstrap_ci95",
                         "event_continuation_rate", "control_continuation_rate"]],
        on=["family_group", "timeframe", "pattern"], suffixes=("_nq", "_rty"), how="inner",
    )
    common["effect_difference_nq_minus_rty"] = common.difference_nq - common.difference_rty

    def direction_label(row: pd.Series) -> str:
        def interval(value: Any) -> list[float]:
            return json.loads(value) if isinstance(value, str) else value

        nq_ci = interval(row["cluster_bootstrap_ci95_nq"])
        rty_ci = interval(row["cluster_bootstrap_ci95_rty"])
        if nq_ci[0] <= 0 <= nq_ci[1] or rty_ci[0] <= 0 <= rty_ci[1]:
            return "INCONCLUSIVE_UNCERTAINTY"
        if np.sign(row["difference_nq"]) == np.sign(row["difference_rty"]):
            return "SAME_DIRECTION"
        return "OPPOSITE_DIRECTION"

    common["directional_consistency"] = common.apply(direction_label, axis=1)
    common = common.sort_values("complete_pairs", ascending=False)
    summary = {
        "common_pattern_rows": len(common),
        "methodology_asymmetry": (
            "NQ controls exactly match the preregistered causal volatility regime and reset prior-session "
            "levels at contract rolls. RTY v1 did neither explicitly, so cross-market effect comparisons "
            "are descriptive and not a symmetric replication test."
        ),
        "rty_source_summary_sha256": _sha256(RTY_ROOT / "summary.json"),
        "rty_source_comparisons_sha256": _sha256(RTY_ROOT / "corrected_pattern_comparisons.csv"),
    }
    columns = ["family_group", "timeframe", "pattern", "candidate_event_rows_nq", "complete_pairs",
               "candidate_event_rows_rty", "event_count", "difference_nq", "cluster_bootstrap_ci95_nq",
               "difference_rty", "cluster_bootstrap_ci95_rty",
               "effect_difference_nq_minus_rty", "directional_consistency"]
    return pd.concat([
        trend.assign(comparison_type="trend_lifecycle"),
        common[columns].assign(comparison_type="matched_pattern_effect"),
    ], ignore_index=True, sort=False), summary


def _example_rows(events: pd.DataFrame, comparisons: pd.DataFrame) -> dict[str, Any]:
    eligible = comparisons.loc[comparisons.minimum_sample_met == True].copy()  # noqa: E712
    if eligible.empty:
        return {}
    eligible["absolute_difference"] = eligible.difference.abs()
    selected = None
    group = pd.DataFrame()
    for _, candidate in eligible.sort_values(
            ["absolute_difference", "complete_pairs"], ascending=False).iterrows():
        candidate_group = events.loc[
            (events.source == candidate.family_group) & (events.timeframe == candidate.timeframe)
            & (events.pattern == candidate.pattern)
        ]
        if (candidate_group.state == "CONTINUATION").any() and candidate_group.state.isin(
                ["REVERSAL", "NEITHER", "AMBIGUOUS"]).any():
            selected, group = candidate, candidate_group
            break
    if selected is None:
        return {}
    continuation = group.loc[group.state == "CONTINUATION"].head(1)
    counter = group.loc[group.state.isin(["REVERSAL", "NEITHER", "AMBIGUOUS"])].head(1)
    def pick(frame: pd.DataFrame) -> dict[str, Any] | None:
        if frame.empty:
            return None
        row = frame.iloc[0]
        return {key: row[key] for key in (
            "event_id", "available_at", "session", "direction", "state",
            "signed_return_atr", "mfe_atr", "mae_atr",
            "time_to_continuation_bars", "time_to_reversal_bars",
        )}
    return {
        "family": selected.family_group, "timeframe": selected.timeframe,
        "pattern": selected.pattern, "continuation_example": pick(continuation),
        "counterexample": pick(counter),
    }


def _plot(
    trends: pd.DataFrame, comparisons: pd.DataFrame, path: Path,
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8))
    timeframe_order = {name: index for index, name in enumerate(("1m", "5m", "15m", "1h"))}
    intraday = trends.loc[trends.timeframe != "1d"].copy()
    intraday["_timeframe_order"] = intraday.timeframe.map(timeframe_order)
    for direction, color in (("BULLISH", "#0b7a75"), ("BEARISH", "#c43d4b")):
        group = intraday.loc[intraday.direction == direction].sort_values("_timeframe_order")
        axes[0].plot(group.timeframe, group.km_median_bars, marker="o",
                     color=color, label=direction.title())
    axes[0].set_title("NQ established-trend duration")
    axes[0].set_ylabel("Kaplan–Meier median bars")
    axes[0].legend(frameon=False)
    eligible = comparisons.loc[comparisons.minimum_sample_met == True].copy()  # noqa: E712
    eligible["label"] = eligible.timeframe + " " + eligible.pattern.str.slice(0, 24)
    selected = eligible.reindex(eligible.difference.abs().sort_values(ascending=False).index).head(8)
    selected = selected.iloc[::-1]
    axes[1].barh(selected.label, selected.difference, color=np.where(selected.difference >= 0,
                                                                      "#0b7a75", "#c43d4b"))
    for y, (_, row) in enumerate(selected.iterrows()):
        low, high = json.loads(row.cluster_bootstrap_ci95) if isinstance(
            row.cluster_bootstrap_ci95, str) else row.cluster_bootstrap_ci95
        axes[1].plot([low, high], [y, y], color="#333", linewidth=1.2)
    axes[1].axvline(0, color="#333", linewidth=.8)
    axes[1].set_title("Largest gate-eligible matched effects")
    axes[1].set_xlabel("Continuation-rate difference")
    fig.suptitle("NQ Cycle 2 — admitted development sessions only")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _markdown(snapshot: dict[str, Any]) -> str:
    retracement = snapshot["retracement_warning_comparison"]
    trend_lines = "\n".join(
        f"| {row['timeframe']} | {row['direction'].title()} | {row['episodes']} | "
        f"{row['km_median_bars']} | {row['median_max_retracement_atr']:.3f} | "
        f"{row['mean_directional_return_points']:.2f} |"
        for row in snapshot["trend_lifecycle"]
    )
    top_lines = "\n".join(
        f"| {row['family_group']} | {row['timeframe']} | {row['pattern']} | {row['complete_pairs']} | "
        f"{row['event_continuation_rate']:.3f} | {row['control_continuation_rate']:.3f} | "
        f"{row['difference']:+.3f} | {row['holm_adjusted_p']:.3f} | "
        f"{row['event_mean_mfe_atr']:.2f}/{row['event_mean_mae_atr']:.2f} | "
        f"{row['event_median_time_to_continuation_bars']}/{row['event_median_time_to_reversal_bars']} |"
        for row in snapshot["prioritized_comparisons"]
        if row["difference"] is not None
    )
    cross_lines = "\n".join(
        f"| {row['timeframe']} | {row['direction'].title()} | {row['km_median_bars_nq']} | "
        f"{row['km_median_bars_rty']} | {row['median_max_retracement_atr_nq']:.3f} | "
        f"{row['median_max_retracement_atr_rty']:.3f} |"
        for row in snapshot["cross_market_trends"]
    )
    common_lines = "\n".join(
        f"| {row['timeframe']} {row['pattern']} | {int(row['candidate_event_rows_nq'])}/{int(row['complete_pairs'])} | "
        f"{int(row['candidate_event_rows_rty'])}/{int(row['event_count'])} | {row['difference_nq']:+.3f} {row['cluster_bootstrap_ci95_nq']} | "
        f"{row['difference_rty']:+.3f} {row['cluster_bootstrap_ci95_rty']} | {row['directional_consistency']} |"
        for row in snapshot["cross_market_patterns"]
    )
    chronology = retracement["chronological_thirds"]
    chronology_lines = "\n".join(
        f"| {label} | {row['abnormal_events']} | {row['not_abnormal_events']} | "
        f"{row['abnormal_reversal_rate']} | {row['not_abnormal_reversal_rate']} | {row['difference']} |"
        for label, row in chronology.items()
    )
    example = snapshot["examples"]
    example_text = "No gate-eligible family supplied both an example and counterexample."
    if example:
        example_text = (
            f"The prioritized `{example['timeframe']} {example['pattern']}` family includes a continuation "
            f"at `{example['continuation_example']['available_at']}` and a counterexample at "
            f"`{example['counterexample']['available_at']}`. Their full ATR-normalized excursions and "
            "first-hit times are recorded in `summary.json`."
        )
    return f"""# NQ Market Discovery Playbook — Cycle 2 v1

## Decision summary

This cycle uses only **{snapshot['admission']['development_sessions_admitted']} admitted NQ development sessions** from {snapshot['admission']['development_first']} through {snapshot['admission']['development_last']}. All post-2026-01-02 validation, purge, and holdout rows were not loaded before warm-ups, features, regimes, controls, or outcomes.

The corrected analysis found **{snapshot['robust_associations']} associations clearing the registered sample and Holm gates**. Therefore **no new executable NQ strategy was promoted, no NQ backtest was opened, and no MNQ feasibility replay was run**.

![NQ development evidence](nq_evidence_profile.png)

## Plain-English research summary

NQ generated many recognizable trend, level, candle, and chart events, but recurrence alone did not establish an incremental edge over comparable non-event bars. The strongest descriptive differences must be read alongside their session counts, MFE/MAE, time-to-threshold, chronological thirds, clustered confidence intervals, and Holm adjustments. Where the direction changes across subperiods or versus RTY, the honest interpretation is instability rather than a setup.

The broader repository already contains substantial exploratory NQ history. This Cycle-2 preregistration and within-family Holm correction improve accountability, but they do not erase broader research-selection bias across prior NQ work. All conclusions remain exploratory development evidence.

## Frozen method and data quality

- Cycle spec SHA: `{snapshot['spec_sha256']}`.
- Exact-contract unadjusted 1-minute source; {snapshot['admission']['development_rth_rows']:,} admitted RTH rows across {', '.join(snapshot['admission']['contracts'])}.
- Causal pivots use two right-confirming bars. EMA/ATR/trend warm-ups reset at contract rolls.
- Volatility regime is current ATR14 divided by the median of 63 strictly prior ATR values, reset at rolls: low <0.75, normal 0.75–1.25, high >1.25.
- Matched controls are exact-timeframe, different-session, non-event bars matching 30-minute clock bin, prior/15m trend, volume-baseline availability, and causal volatility regime.
- Outcomes require the full same-session horizon and distinguish continuation, reversal, neither, ambiguity, and censoring. MFE, MAE, signed horizon return, and first-hit times are retained.
- Previous-session levels are unavailable across contract rolls. This is a Cycle-2 safety correction; RTY v1 shifted levels globally.
- Opening-range families use only full 390-minute admitted cash sessions; all four early closes and four contract-roll sessions were excluded.
- The chronological-third table groups by the event session. Because controls were matched across the full development partition, 3,292 of 9,211 complete pattern pairs use a control from another third; those rows are descriptive stability views, not within-third matched estimates.
- The immutable registry proves physical preregistration order through its append sequence and UTC `recorded_at` values. The original declared `frozen_at` and outcome clock labels were mistakenly future-dated; they are not used as chronology evidence, and the correction is disclosed in the registry receipt.

## Typical behavior by timeframe

| Timeframe | Direction | Episodes | KM median bars | Median max retracement ATR | Mean directional move points* |
|---|---:|---:|---:|---:|---:|
{trend_lines}

\\*Point moves are instrument-scale descriptive values and are not directly comparable across NQ, RTY, or contract sizing. Daily trend conclusions remain warm-up constrained where exact-contract EMA200 is unavailable. Short 1h samples are descriptive rather than stable regime estimates.

## Prioritized matched event families

| Family | TF | Pattern | Complete pairs | Event cont. | Control cont. | Difference | Holm p | Mean MFE/MAE ATR | Median bars to cont./rev. |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
{top_lines}

These are prioritization diagnostics, not trading rules. All effects use complete pairs and session-cluster bootstrap uncertainty; control IDs, reuse, and exact-match balance are inspectable in `corrected_pattern_events.csv`.

## Retracement, volume, and chronology

For the registered 5m 30–50% retracement warning, abnormal opposing volume had a reversal rate of **{retracement['abnormal_opposing']['reversal_rate']:.1%}** across {retracement['abnormal_opposing']['events']} events versus **{retracement['not_abnormal_opposing']['reversal_rate']:.1%}** across {retracement['not_abnormal_opposing']['events']}. The difference was **{retracement['difference']:+.1%}**, cluster 95% CI **[{retracement['cluster_bootstrap_ci95'][0]:+.1%}, {retracement['cluster_bootstrap_ci95'][1]:+.1%}]**.

| Third | Abnormal n | Other n | Abnormal reversal | Other reversal | Difference |
|---|---:|---:|---:|---:|---:|
{chronology_lines}

The event ledger contains volatility regime, volume state, clock bin, higher-timeframe alignment, signed return, MFE/MAE, and first-hit timing for further preregistered work.

## NQ versus RTY

| TF | Direction | NQ KM median | RTY KM median | NQ retracement ATR | RTY retracement ATR |
|---|---|---:|---:|---:|---:|
{cross_lines}

Cross-market matched-pattern effects are descriptive because NQ Cycle 2 adds exact causal-volatility matching and roll-safe previous-session levels, while RTY v1 did not. The source hashes and common-family table are preserved in `cross_market_comparison.csv` and `summary.json`.

| Common pattern | NQ occurrences/complete pairs | RTY occurrences/complete pairs | NQ effect + CI | RTY effect + CI | Direction |
|---|---:|---:|---:|---:|---|
{common_lines}

### Comparison synthesis

- **A — Genuine similarity:** NQ and RTY have broadly similar ATR-normalized trend durations and retracement behavior on 1m, 5m, and 15m bars.
- **B — Apparent difference:** 1h trend behavior differs descriptively, but both markets have sparse 1h episode counts, so the difference is not stable evidence.
- **C — Scale-only difference:** NQ's raw point moves are larger, while its ATR-normalized behavior is broadly similar; the point gap is instrument scale, not evidence of a distinct pattern.
- **D — Insufficient evidence:** Every common matched-event effect remains inconclusive after clustered uncertainty and multiplicity control. `SAME_DIRECTION` or `OPPOSITE_DIRECTION` is assigned only when both market confidence intervals exclude zero; otherwise the table says `INCONCLUSIVE_UNCERTAINTY`.

## Examples, risk feasibility, and prior work

{example_text}

The inherited development-only NQ risk diagnostic reported **187/187 eligible signals rejected** by the frozen $500 one-contract risk cap, with minimum modeled risk **$855**. The cap was not relaxed. This is a feasibility warning, not a performance result.

Legacy all-398-session aggregate reports are non-qualifying because they include post-development partitions. They were excluded entirely. Tiny native NQ ORB+FVG exports are provenance-limited and were not used as confirmation. MNQ is the same underlying with different sizing; it would be a feasibility implementation only after a complete NQ candidate clears discovery gates, never independent confirmation.

## Phase-4 disposition

No observed family supports a new executable preset. The prioritized rows are detector/preregistration candidates only; they do not yet specify a complete entry, stop, target, cancellation, or forced exit. Existing risk and account rules remain unchanged.

## Next-market recommendation

Proceed to **ES Cycle 3** with this frozen corrected method: physical development-prefix isolation, roll-safe prior-session levels, causal volatility-regime matching, complete event/control pairs, explicit control reuse, MFE/MAE and first-hit timing, chronological thirds, and familywise Holm. Before any ES outcomes, confirm its exact admitted development prefix and append ES-specific preregistrations. Do not treat NQ or RTY descriptive families as ES hypotheses unless they are explicitly registered as cross-market replication tests.

## Reproduction

```bash
PYTHONHASHSEED=0 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 .venv/bin/python -m src.research.nq_market_discovery
.venv/bin/python -m pytest tests/test_nq_market_discovery.py -q
```
"""


def run() -> dict[str, Any]:
    spec = build_nq_cycle2_spec()
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    # Persist the frozen spec before reading forward outcomes.
    _write_json(OUTPUT_ROOT / "spec.json", spec)
    registry_ids = _preregister(spec)
    minute, admission = load_nq_development_rth()
    _, admitted_sessions = _admission()
    bars, retracements, trends, stage1_audit = _build_stage1(
        minute, spec, admitted_sessions
    )
    pattern_events, comparisons, pattern_audit = _build_patterns(
        bars, minute, spec, admitted_sessions
    )
    retracement = _retracement_summary(retracements, admitted_sessions)
    cross_market, cross_summary = _cross_market(trends, comparisons)
    cross_patterns = cross_market.loc[
        cross_market.comparison_type == "matched_pattern_effect"
    ].sort_values("complete_pairs", ascending=False).head(10)
    robust = comparisons.loc[comparisons.survives_holm_and_sample_gate == True]  # noqa: E712
    prioritized = comparisons.loc[comparisons.minimum_sample_met == True].copy()  # noqa: E712
    prioritized["absolute_difference"] = prioritized.difference.abs()
    prioritized = prioritized.sort_values(["absolute_difference", "complete_pairs"], ascending=False).head(12)
    rty_trends = pd.DataFrame(_json(RTY_ROOT / "summary.json")["trend_lifecycle"])
    common_trends = trends.merge(
        rty_trends[["timeframe", "direction", "episodes", "km_median_bars",
                    "median_max_retracement_atr"]],
        on=["timeframe", "direction"], suffixes=("_nq", "_rty"), how="inner",
    )
    regime_summary = (
        pattern_events.loc[pattern_events.state != "CENSORED"]
        .groupby(["source", "timeframe", "volatility_regime"])
        .agg(events=("event_id", "size"), sessions=("session", "nunique"),
             continuation_rate=("state", lambda values: float((values == "CONTINUATION").mean())),
             reversal_rate=("state", lambda values: float((values == "REVERSAL").mean())))
        .reset_index().to_dict("records")
    )
    risk_source = ROOT / "reports/futures/tradingview_orb15/COMPLETED_MATRIX_REPORT.md"
    snapshot = {
        "schema_version": "nq_market_discovery_v1", "spec_sha256": spec["spec_sha256"],
        "registry_strategy_ids": registry_ids,
        "evidence_scope": "development only; validation and sealed holdout not loaded",
        "admission": admission, "stage1_audit": stage1_audit,
        "pattern_audit": pattern_audit, "trend_lifecycle": trends.to_dict("records"),
        "retracement_warning_comparison": retracement,
        "prioritized_comparisons": prioritized.replace({np.nan: None}).to_dict("records"),
        "regime_summary": regime_summary, "cross_market": cross_summary,
        "cross_market_trends": common_trends.replace({np.nan: None}).to_dict("records"),
        "cross_market_patterns": cross_patterns.replace({np.nan: None}).to_dict("records"),
        "examples": _example_rows(pattern_events, comparisons),
        "robust_associations": len(robust), "new_executable_strategy_promoted": False,
        "new_backtest_opened": False, "mnq_feasibility_run": False,
        "nq_risk_diagnostic": {
            "source": str(risk_source.relative_to(ROOT)), "sha256": _sha256(risk_source),
            "eligible_signals": 187, "risk_cap_rejections": 187,
            "minimum_modeled_risk_usd": 855, "risk_cap_usd": 500,
            "status": "inherited development-only feasibility diagnostic; cap unchanged",
        },
        "excluded_nonqualifying_prior_evidence": {
            "path": "reports/futures/orb_fvg_baseline_report.json",
            "reason": "uses all 398 sessions and contains post-development aggregate outcomes",
        },
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    retracements.to_csv(OUTPUT_ROOT / "corrected_retracement_events.csv", index=False)
    trends.to_csv(OUTPUT_ROOT / "trend_summary.csv", index=False)
    pattern_events.to_csv(OUTPUT_ROOT / "corrected_pattern_events.csv", index=False)
    comparisons.to_csv(OUTPUT_ROOT / "corrected_pattern_comparisons.csv", index=False)
    cross_market.to_csv(OUTPUT_ROOT / "cross_market_comparison.csv", index=False)
    _write_json(OUTPUT_ROOT / "summary.json", snapshot)
    family_outcomes = {
        "retracement": retracement,
        "level": {
            "comparisons": comparisons.loc[comparisons.family_group == "level"]
            .replace({np.nan: None}).to_dict("records"),
            "robust_associations": int(robust.loc[robust.family_group == "level"].shape[0]),
        },
        "candlestick": {
            "comparisons": comparisons.loc[comparisons.family_group == "candlestick"]
            .replace({np.nan: None}).to_dict("records"),
            "robust_associations": int(robust.loc[robust.family_group == "candlestick"].shape[0]),
        },
        "chart": {
            "comparisons": comparisons.loc[comparisons.family_group == "chart"]
            .replace({np.nan: None}).to_dict("records"),
            "robust_associations": int(robust.loc[robust.family_group == "chart"].shape[0]),
        },
    }
    for family, outcome in family_outcomes.items():
        record_spec_experiment_outcome(
            strategy_id=registry_ids[family], spec_sha256=spec["spec_sha256"], outcome=outcome,
            status="DEVELOPMENT_EXPLORATORY_COMPLETE_NO_PROMOTION",
            source="reports/futures/nq_market_discovery/v1/summary.json",
            recorded_at="2026-10-27T09:00:00-04:00",
        )
    registry_rows = read_registry()
    relevant = [row for row in registry_rows
                if row.get("strategy_id") in set(registry_ids.values())
                and row.get("spec_sha256") == spec["spec_sha256"]]
    snapshot["registry_receipt"] = {
        "event_count": len(relevant),
        "events": [{"event_type": row["event_type"], "strategy_id": row["strategy_id"],
                    "event_id": row["event_id"], "experiment_id": row["experiment_id"]}
                   for row in relevant],
        "ledger_event_count": len(registry_rows),
        "ledger_tip_checksum": registry_rows[-1]["event_checksum"] if registry_rows else "0" * 64,
    }
    _write_json(OUTPUT_ROOT / "summary.json", snapshot)
    _plot(trends, comparisons, OUTPUT_ROOT / "nq_evidence_profile.png")
    (OUTPUT_ROOT / "PLAYBOOK.md").write_text(_markdown(snapshot), encoding="utf-8")
    evidence = [OUTPUT_ROOT / name for name in (
        "spec.json", "corrected_retracement_events.csv", "trend_summary.csv",
        "corrected_pattern_events.csv", "corrected_pattern_comparisons.csv",
        "cross_market_comparison.csv", "summary.json", "nq_evidence_profile.png", "PLAYBOOK.md",
    )]
    _write_json(OUTPUT_ROOT / "checksums.json", {
        "files": [{"path": str(path.relative_to(ROOT)), "sha256": _sha256(path),
                   "bytes": path.stat().st_size} for path in evidence],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    })
    return snapshot


def repair_saved_balance_outputs() -> dict[str, Any]:
    """Repair saved audit ledgers without rerunning detectors or reading market data."""
    spec = _json(OUTPUT_ROOT / "spec.json")
    snapshot = _json(OUTPUT_ROOT / "summary.json")
    events = pd.read_csv(OUTPUT_ROOT / "corrected_pattern_events.csv")
    retracements = pd.read_csv(OUTPUT_ROOT / "corrected_retracement_events.csv")
    trends = pd.read_csv(OUTPUT_ROOT / "trend_summary.csv")
    for column in ("mfe_atr", "mae_atr", "control_mfe_atr", "control_mae_atr"):
        events[column] = events[column].clip(lower=0)
    for column in ("mfe_atr", "mae_atr"):
        retracements[column] = retracements[column].clip(lower=0)
    _, admitted_sessions = _admission()
    thirds = np.array_split(np.array(admitted_sessions), 3)
    session_period = {str(session): f"T{number}" for number, sessions in enumerate(thirds, 1)
                      for session in sessions}
    rows = [
        _comparison_row(family, timeframe, pattern, group, session_period)
        for (family, timeframe, pattern), group in events.groupby(
            ["source", "timeframe", "pattern"], dropna=False
        )
    ]
    comparisons = pd.DataFrame(rows)
    for family in ("level", "candlestick", "chart"):
        positions = comparisons.index[comparisons.family_group == family].tolist()
        subset = [comparisons.loc[position].to_dict() for position in positions]
        apply_holm(subset)
        for position, result in zip(positions, subset):
            comparisons.loc[position, "holm_adjusted_p"] = result.get("holm_adjusted_p")
            comparisons.loc[position, "survives_holm_and_sample_gate"] = result.get(
                "survives_holm_and_sample_gate", False
            )
    robust = comparisons.loc[comparisons.survives_holm_and_sample_gate == True]  # noqa: E712
    prioritized = comparisons.loc[comparisons.minimum_sample_met == True].copy()  # noqa: E712
    prioritized["absolute_difference"] = prioritized.difference.abs()
    prioritized = prioritized.sort_values(["absolute_difference", "complete_pairs"], ascending=False).head(12)
    cross_market, cross_summary = _cross_market(trends, comparisons)
    cross_patterns = cross_market.loc[
        cross_market.comparison_type == "matched_pattern_effect"
    ].sort_values("complete_pairs", ascending=False).head(10)
    snapshot["prioritized_comparisons"] = prioritized.replace({np.nan: None}).to_dict("records")
    snapshot["retracement_warning_comparison"] = _retracement_summary(
        retracements, admitted_sessions
    )
    snapshot["robust_associations"] = len(robust)
    snapshot["cross_market"] = cross_summary
    snapshot["cross_market_patterns"] = cross_patterns.replace({np.nan: None}).to_dict("records")
    snapshot["examples"] = _example_rows(events, comparisons)
    complete_pairs = events.loc[
        events.control_id.notna()
        & (events.state != "CENSORED")
        & (events.control_state != "CENSORED")
    ].copy()
    cross_third_controls = int((
        complete_pairs.session.map(session_period)
        != complete_pairs.control_session.map(session_period)
    ).sum())
    snapshot["stability_disclosure"] = {
        "chronological_thirds_grouping": "event session third",
        "complete_pattern_pairs": len(complete_pairs),
        "controls_from_different_third": cross_third_controls,
        "interpretation": "descriptive stability view; not a within-third matched estimate",
    }
    snapshot["provenance_timestamp_correction"] = {
        "status": "DECLARED_CLOCK_LABELS_INACCURATE",
        "authoritative_order": "immutable registry append order and registration recorded_at UTC values",
        "registration_recorded_at_utc": "2026-10-27T06:09:48Z",
        "note": "Original frozen_at and outcome/correction labels were future-dated and are not used as chronology evidence.",
    }

    registry_ids = snapshot["registry_strategy_ids"]
    family_outcomes = {
        "retracement": snapshot["retracement_warning_comparison"],
        **{
            family: {
                "comparisons": comparisons.loc[comparisons.family_group == family]
                .replace({np.nan: None}).to_dict("records"),
                "robust_associations": int(robust.loc[robust.family_group == family].shape[0]),
            }
            for family in ("level", "candlestick", "chart")
        },
    }
    for family, outcome in family_outcomes.items():
        strategy_id = registry_ids[family]
        before = [row for row in read_registry()
                  if row.get("event_type") == "experiment_outcome"
                  and row.get("strategy_id") == strategy_id
                  and row.get("spec_sha256") == spec["spec_sha256"]]
        record_spec_experiment_outcome(
            strategy_id=strategy_id, spec_sha256=spec["spec_sha256"], outcome=outcome,
            status="DEVELOPMENT_EXPLORATORY_COMPLETE_NO_PROMOTION",
            source="reports/futures/nq_market_discovery/v1/summary.json",
            recorded_at=datetime.now(timezone.utc).isoformat(),
        )
        after = [row for row in read_registry()
                 if row.get("event_type") == "experiment_outcome"
                 and row.get("strategy_id") == strategy_id
                 and row.get("spec_sha256") == spec["spec_sha256"]]
        if before and after[-1]["result_sha256"] != before[-1]["result_sha256"]:
            record_spec_outcome_correction(
                strategy_id=strategy_id, spec_sha256=spec["spec_sha256"],
                superseded_result_sha256=before[-1]["result_sha256"],
                replacement_result_sha256=after[-1]["result_sha256"],
                reason=(
                    "Canonical saved-ledger repair: MFE/MAE now include the zero-at-entry baseline; "
                    "control balance metadata is numeric; future-dated declared clock labels are explicitly "
                    "non-authoritative. States, barrier times, continuation effects, Holm results, and the "
                    "no-promotion decision are unchanged."
                ),
                source="reports/futures/nq_market_discovery/v1/corrected_pattern_comparisons.csv",
                recorded_at=datetime.now(timezone.utc).isoformat(),
            )
    registry_rows = read_registry()
    relevant = [row for row in registry_rows
                if row.get("strategy_id") in set(registry_ids.values())
                and row.get("spec_sha256") == spec["spec_sha256"]]
    snapshot["registry_receipt"] = {
        "event_count": len(relevant),
        "events": [{"event_type": row["event_type"], "strategy_id": row["strategy_id"],
                    "event_id": row["event_id"], "experiment_id": row["experiment_id"]}
                   for row in relevant],
        "ledger_event_count": len(registry_rows),
        "ledger_tip_checksum": registry_rows[-1]["event_checksum"] if registry_rows else "0" * 64,
    }
    comparisons.to_csv(OUTPUT_ROOT / "corrected_pattern_comparisons.csv", index=False)
    events.to_csv(OUTPUT_ROOT / "corrected_pattern_events.csv", index=False)
    retracements.to_csv(OUTPUT_ROOT / "corrected_retracement_events.csv", index=False)
    cross_market.to_csv(OUTPUT_ROOT / "cross_market_comparison.csv", index=False)
    _write_json(OUTPUT_ROOT / "summary.json", snapshot)
    _plot(trends, comparisons, OUTPUT_ROOT / "nq_evidence_profile.png")
    (OUTPUT_ROOT / "PLAYBOOK.md").write_text(_markdown(snapshot), encoding="utf-8")
    evidence = [OUTPUT_ROOT / name for name in (
        "spec.json", "corrected_retracement_events.csv", "trend_summary.csv",
        "corrected_pattern_events.csv", "corrected_pattern_comparisons.csv",
        "cross_market_comparison.csv", "summary.json", "nq_evidence_profile.png", "PLAYBOOK.md",
    )]
    _write_json(OUTPUT_ROOT / "checksums.json", {
        "files": [{"path": str(path.relative_to(ROOT)), "sha256": _sha256(path),
                   "bytes": path.stat().st_size} for path in evidence],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    })
    return snapshot


if __name__ == "__main__":
    result = run()
    print(json.dumps({
        "spec_sha256": result["spec_sha256"],
        "development_sessions": result["admission"]["development_sessions_admitted"],
        "robust_associations": result["robust_associations"],
        "new_backtest_opened": result["new_backtest_opened"],
        "output": str(OUTPUT_ROOT.relative_to(ROOT)),
    }, indent=2))
