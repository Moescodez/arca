"""Stage 1 causal trend, retracement, volume, and exit research.

The implementation is intentionally numeric and deterministic.  It consumes
only admitted development bars, keeps feature-time events separate from
forward labels, and never opens the validation or final holdout partitions.
"""

from __future__ import annotations

import hashlib
import gzip
import json
import math
from collections import defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.agent_inventory import build_agent_inventory
from src.research.advanced_price_action.event_schema import OutcomeLabel, ResearchEvent
from src.research.advanced_price_action.stage1_spec import build_stage1_spec


REPORT_ROOT = ROOT / "reports/futures/advanced_price_action"
ADMISSION_PATH = ROOT / "reports/futures/RTY_M2K_stage1_dataset_admission.json"
NORMALIZED_ROOT = ROOT / "data/futures/massive/normalized"
TIMEFRAME_NAMES = {1: "1m", 5: "5m", 15: "15m", 60: "1h", 390: "1d"}
CHECKPOINT_VERSION = 2


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) + "\n")


def _event_from_dict(row: dict[str, Any]) -> ResearchEvent:
    converted = dict(row)
    for name in ("event_start", "formation_at", "available_at"):
        converted[name] = pd.Timestamp(converted[name]).to_pydatetime()
    converted["quality_flags"] = tuple(converted.get("quality_flags") or [])
    converted["research_labels"] = tuple(converted.get("research_labels") or [])
    return ResearchEvent(**converted)


def _label_from_dict(row: dict[str, Any]) -> OutcomeLabel:
    converted = dict(row)
    converted["horizon_end"] = pd.Timestamp(converted["horizon_end"]).to_pydatetime()
    return OutcomeLabel(**converted)


def _load_checkpoint(path: Path, *, spec_sha256: str, data_sha256: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        payload = json.load(handle)
    if (payload.get("checkpoint_version") not in {None, CHECKPOINT_VERSION}
            or payload.get("spec_sha256") != spec_sha256
            or payload.get("data_sha256") != data_sha256):
        return None
    return payload


def _save_checkpoint(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    with gzip.open(temporary, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True, separators=(",", ":"), default=str)
    temporary.replace(path)


def load_admitted_rth(product: str) -> pd.DataFrame:
    admission = json.loads(ADMISSION_PATH.read_text(encoding="utf-8"))
    product_admission = next(row for row in admission["products"] if row["product"] == product)
    admitted_sessions = {
        row["session_end_date"] for row in product_admission["session_quality"] if row["admitted"]
    }
    path = NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz"
    frame = pd.read_csv(
        path,
        usecols=[
            "timestamp_utc", "open", "high", "low", "close", "volume",
            "session_end_date", "selected_contract", "roll_event",
        ],
    )
    frame["bar_start_utc"] = pd.to_datetime(frame.pop("timestamp_utc"), utc=True)
    frame["bar_start_et"] = frame["bar_start_utc"].dt.tz_convert("America/New_York")
    clock = frame["bar_start_et"].dt.hour * 60 + frame["bar_start_et"].dt.minute
    same_date = frame["bar_start_et"].dt.strftime("%Y-%m-%d") == frame["session_end_date"].astype(str)
    mask = (
        frame["session_end_date"].astype(str).isin(admitted_sessions)
        & same_date & clock.between(570, 959)
    )
    result = frame.loc[mask].copy().sort_values("bar_start_utc", kind="stable").reset_index(drop=True)
    result["instrument"] = product
    return result


def resample_rth(frame: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Build completed bars independently inside each admitted RTH session."""
    rows: list[dict[str, Any]] = []
    for session, group in frame.groupby("session_end_date", sort=True):
        local = group["bar_start_et"]
        minute_from_open = (local.dt.hour * 60 + local.dt.minute) - 570
        bucket = (minute_from_open // minutes).astype(int)
        expected = minutes
        for _, subset in group.groupby(bucket, sort=True):
            if len(subset) != expected:
                continue
            first, last = subset.iloc[0], subset.iloc[-1]
            rows.append({
                "instrument": first["instrument"],
                "selected_contract": last["selected_contract"],
                "session_end_date": str(session),
                "bar_start_utc": first["bar_start_utc"],
                "bar_start_et": first["bar_start_et"],
                "bar_end_utc": last["bar_start_utc"] + pd.Timedelta(minutes=1),
                "bar_end_et": last["bar_start_et"] + pd.Timedelta(minutes=1),
                "open": float(first["open"]),
                "high": float(subset["high"].max()),
                "low": float(subset["low"].min()),
                "close": float(last["close"]),
                "volume": float(subset["volume"].sum()),
                "roll_event": bool(subset["roll_event"].astype(bool).any()),
                "source_bar_count": len(subset),
            })
    return pd.DataFrame(rows).sort_values("bar_start_utc", kind="stable").reset_index(drop=True)


def add_volume_states(frame: pd.DataFrame, baseline_sessions: int = 63) -> pd.DataFrame:
    result = frame.copy()
    history: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=baseline_sessions))
    medians: list[float] = []
    counts: list[int] = []
    ratios: list[float] = []
    states: list[str] = []
    for row in result.itertuples():
        slot = pd.Timestamp(row.bar_start_et).strftime("%H:%M")
        observed = history[slot]
        count = len(observed)
        median = float(np.median(observed)) if count >= baseline_sessions else math.nan
        ratio = float(row.volume) / median if math.isfinite(median) and median > 0 else math.nan
        if not math.isfinite(ratio):
            state = "UNKNOWN"
        elif ratio < 0.70:
            state = "LOW_VOLUME"
        elif ratio < 1.30:
            state = "NORMAL_VOLUME"
        elif ratio < 2.00:
            state = "ELEVATED_VOLUME"
        else:
            state = "EXCEPTIONAL_VOLUME"
        counts.append(count)
        medians.append(median)
        ratios.append(ratio)
        states.append(state)
        observed.append(float(row.volume))
    result["volume_baseline_count"] = counts
    result["volume_baseline_median"] = medians
    result["relative_volume"] = ratios
    result["volume_state"] = states
    return result


def _pivot_is_high(highs: np.ndarray, index: int, left: int, right: int) -> bool:
    value = highs[index]
    return value > np.max(highs[index-left:index]) and value >= np.max(highs[index+1:index+right+1])


def _pivot_is_low(lows: np.ndarray, index: int, left: int, right: int) -> bool:
    value = lows[index]
    return value < np.min(lows[index-left:index]) and value <= np.min(lows[index+1:index+right+1])


def add_trend_features(frame: pd.DataFrame, spec: dict[str, Any]) -> pd.DataFrame:
    """Calculate causal pivots, EMAs, ATR, and trend state per contract segment."""
    segments: list[pd.DataFrame] = []
    pivot_spec = spec["pivot"]
    left, right = pivot_spec["left_bars"], pivot_spec["right_bars"]
    for _, raw in frame.groupby("selected_contract", sort=False):
        segment = raw.copy().reset_index(drop=True)
        close, high, low = segment["close"], segment["high"], segment["low"]
        previous_close = close.shift(1)
        true_range = pd.concat([
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ], axis=1).max(axis=1)
        segment["atr14"] = true_range.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
        for span in (20, 50, 200):
            segment[f"ema{span}"] = close.ewm(span=span, adjust=False, min_periods=span).mean()
            segment[f"ema{span}_slope"] = segment[f"ema{span}"].diff(5)
        segment["atr_regime_ratio"] = segment["atr14"] / segment["atr14"].rolling(63, min_periods=63).median()

        n = len(segment)
        confirmed_high_price = np.full(n, np.nan)
        confirmed_low_price = np.full(n, np.nan)
        confirmed_high_source = np.full(n, -1, dtype=int)
        confirmed_low_source = np.full(n, -1, dtype=int)
        highs, lows = high.to_numpy(), low.to_numpy()
        for available_index in range(left + right, n):
            pivot_index = available_index - right
            if _pivot_is_high(highs, pivot_index, left, right):
                confirmed_high_price[available_index] = highs[pivot_index]
                confirmed_high_source[available_index] = pivot_index
            if _pivot_is_low(lows, pivot_index, left, right):
                confirmed_low_price[available_index] = lows[pivot_index]
                confirmed_low_source[available_index] = pivot_index
        segment["confirmed_high_price"] = confirmed_high_price
        segment["confirmed_low_price"] = confirmed_low_price
        segment["confirmed_high_source_pos"] = confirmed_high_source
        segment["confirmed_low_source_pos"] = confirmed_low_source

        confirmed_highs: list[tuple[int, float]] = []
        confirmed_lows: list[tuple[int, float]] = []
        states, stages, breaks, last_highs, last_lows, regimes = [], [], [], [], [], []
        previous_direction = "NEUTRAL"
        for index, row in segment.iterrows():
            if math.isfinite(row.confirmed_high_price):
                confirmed_highs.append((int(row.confirmed_high_source_pos), float(row.confirmed_high_price)))
            if math.isfinite(row.confirmed_low_price):
                confirmed_lows.append((int(row.confirmed_low_source_pos), float(row.confirmed_low_price)))
            latest_high = confirmed_highs[-1][1] if confirmed_highs else math.nan
            latest_low = confirmed_lows[-1][1] if confirmed_lows else math.nan
            bull_structure = (
                len(confirmed_highs) >= 2 and len(confirmed_lows) >= 2
                and confirmed_highs[-1][1] > confirmed_highs[-2][1]
                and confirmed_lows[-1][1] > confirmed_lows[-2][1]
            )
            bear_structure = (
                len(confirmed_highs) >= 2 and len(confirmed_lows) >= 2
                and confirmed_highs[-1][1] < confirmed_highs[-2][1]
                and confirmed_lows[-1][1] < confirmed_lows[-2][1]
            )
            ema_bull = (
                math.isfinite(row.ema20) and math.isfinite(row.ema50)
                and row.close > row.ema20 > row.ema50 and row.ema20_slope > 0
            )
            ema_bear = (
                math.isfinite(row.ema20) and math.isfinite(row.ema50)
                and row.close < row.ema20 < row.ema50 and row.ema20_slope < 0
            )
            broke_against = (
                previous_direction == "BULLISH" and math.isfinite(latest_low) and row.close < latest_low
            ) or (
                previous_direction == "BEARISH" and math.isfinite(latest_high) and row.close > latest_high
            )
            if bull_structure and ema_bull:
                direction = "BULLISH"
            elif bear_structure and ema_bear:
                direction = "BEARISH"
            elif broke_against or (bull_structure and not ema_bull) or (bear_structure and not ema_bear):
                direction = "TRANSITIONING"
            else:
                direction = "NEUTRAL"

            atr = float(row.atr14) if math.isfinite(row.atr14) else math.nan
            if direction == "BULLISH" and math.isfinite(latest_low) and math.isfinite(atr) and atr > 0:
                progress = (row.close - latest_low) / atr
            elif direction == "BEARISH" and math.isfinite(latest_high) and math.isfinite(atr) and atr > 0:
                progress = (latest_high - row.close) / atr
            else:
                progress = math.nan
            established_bull = (
                direction == "BULLISH" and math.isfinite(row.ema200)
                and row.ema20 > row.ema50 > row.ema200
                and row.ema20_slope > 0 and row.ema50_slope > 0 and row.ema200_slope > 0
                and progress >= 1.0
            )
            established_bear = (
                direction == "BEARISH" and math.isfinite(row.ema200)
                and row.ema20 < row.ema50 < row.ema200
                and row.ema20_slope < 0 and row.ema50_slope < 0 and row.ema200_slope < 0
                and progress >= 1.0
            )
            stage = "ESTABLISHED" if established_bull or established_bear else (
                "PROVISIONAL" if direction in {"BULLISH", "BEARISH"} else "NONE"
            )
            ratio = float(row.atr_regime_ratio) if math.isfinite(row.atr_regime_ratio) else math.nan
            regime = "UNKNOWN" if not math.isfinite(ratio) else (
                "HIGH_VOLATILITY" if ratio >= 1.30 else "LOW_VOLATILITY" if ratio < 0.70 else "NORMAL_VOLATILITY"
            )
            states.append(direction)
            stages.append(stage)
            breaks.append(bool(broke_against))
            last_highs.append(latest_high)
            last_lows.append(latest_low)
            regimes.append(regime)
            if direction in {"BULLISH", "BEARISH"}:
                previous_direction = direction
        segment["trend_state"] = states
        segment["trend_stage"] = stages
        segment["structure_break_against"] = breaks
        segment["last_confirmed_high"] = last_highs
        segment["last_confirmed_low"] = last_lows
        segment["market_regime"] = regimes
        segments.append(segment)
    return pd.concat(segments, ignore_index=True).sort_values("bar_start_utc", kind="stable").reset_index(drop=True)


def trend_events(frame: pd.DataFrame, product: str, timeframe: int,
                 spec: dict[str, Any]) -> list[ResearchEvent]:
    events: list[ResearchEvent] = []
    previous: tuple[str, str, str] | None = None
    for row in frame.itertuples():
        current = (row.selected_contract, row.trend_state, row.trend_stage)
        if current == previous:
            continue
        flags = []
        if not math.isfinite(row.ema200):
            flags.append("EMA200_UNAVAILABLE")
        if row.roll_event:
            flags.append("ROLL_TRANSITION_SESSION")
        event = ResearchEvent(
            instrument=product, contract=str(row.selected_contract), exchange="XCME",
            timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
            timeframe=TIMEFRAME_NAMES[timeframe], data_source="Massive futures REST API",
            admission_status="ADMITTED_WITH_EXCLUSIONS", family="TREND_STATE_TRANSITION",
            version="trend_lifecycle_v1", parameters_sha256=spec["spec_sha256"],
            event_start=pd.Timestamp(row.bar_start_utc).to_pydatetime(),
            formation_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
            available_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
            direction=row.trend_state if row.trend_state in {"BULLISH", "BEARISH"} else "NEUTRAL",
            price_boundaries={
                "last_confirmed_high": None if not math.isfinite(row.last_confirmed_high) else float(row.last_confirmed_high),
                "last_confirmed_low": None if not math.isfinite(row.last_confirmed_low) else float(row.last_confirmed_low),
            },
            invalidation={"rule": "opposite confirmed structural break or loss of EMA20 alignment"},
            required_history={"pivot_left": 2, "pivot_right": 2, "ema_bars": [20, 50, 200]},
            feature_availability={"price": row.bar_end_utc.isoformat(), "pivots": row.bar_end_utc.isoformat()},
            trend_state=f"{row.trend_state}:{row.trend_stage}", market_regime=row.market_regime,
            evidence={
                "close": float(row.close), "ema20": None if not math.isfinite(row.ema20) else float(row.ema20),
                "ema50": None if not math.isfinite(row.ema50) else float(row.ema50),
                "ema200": None if not math.isfinite(row.ema200) else float(row.ema200),
                "atr14": None if not math.isfinite(row.atr14) else float(row.atr14),
            },
            units={"price": "index_points", "atr14": "index_points"},
            quality_flags=tuple(flags), research_labels=("development_only",),
        )
        events.append(event)
        previous = current
    return events


def trend_episodes(frame: pd.DataFrame, product: str, timeframe: int) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    for contract, segment in frame.groupby("selected_contract", sort=False):
        segment = segment.reset_index(drop=True)
        active: dict[str, Any] | None = None
        for index, row in segment.iterrows():
            established = row.trend_stage == "ESTABLISHED" and row.trend_state in {"BULLISH", "BEARISH"}
            if established and (active is None or active["direction"] != row.trend_state):
                if active is not None:
                    active["right_censored"] = False
                    active["end_reason"] = "state_change"
                    episodes.append(active)
                active = {
                    "product": product, "contract": contract, "timeframe": TIMEFRAME_NAMES[timeframe],
                    "direction": row.trend_state, "start": row.bar_end_utc.isoformat(),
                    "end": row.bar_end_utc.isoformat(), "bars": 1,
                    "sessions": {str(row.session_end_date)}, "start_close": float(row.close),
                    "end_close": float(row.close), "max_retracement_atr": 0.0,
                    "right_censored": False, "end_reason": "",
                    "running_extreme": float(row.high if row.trend_state == "BULLISH" else row.low),
                    "start_atr": float(row.atr14),
                }
            elif established and active is not None:
                active["bars"] += 1
                active["end"] = row.bar_end_utc.isoformat()
                active["end_close"] = float(row.close)
                active["sessions"].add(str(row.session_end_date))
                if active["direction"] == "BULLISH":
                    active["running_extreme"] = max(active["running_extreme"], float(row.high))
                    retreat = (active["running_extreme"] - float(row.low)) / active["start_atr"]
                else:
                    active["running_extreme"] = min(active["running_extreme"], float(row.low))
                    retreat = (float(row.high) - active["running_extreme"]) / active["start_atr"]
                active["max_retracement_atr"] = max(active["max_retracement_atr"], retreat)
            elif active is not None:
                active["right_censored"] = False
                active["end_reason"] = "opposite_state" if row.trend_state not in {"NEUTRAL", "TRANSITIONING"} else row.trend_state.lower()
                episodes.append(active)
                active = None
        if active is not None:
            active["right_censored"] = True
            active["end_reason"] = "contract_segment_end"
            episodes.append(active)
    for episode in episodes:
        episode["distinct_sessions"] = len(episode.pop("sessions"))
        episode["duration_minutes"] = int(episode["bars"] * timeframe)
        sign = 1 if episode["direction"] == "BULLISH" else -1
        episode["directional_return_points"] = round(
            sign * (episode["end_close"] - episode["start_close"]), 6
        )
        episode.pop("running_extreme", None)
        episode.pop("start_atr", None)
    return episodes


def kaplan_meier_summary(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    if not episodes:
        return {"episodes": 0, "completed": 0, "right_censored": 0, "km_median_bars": None}
    durations = np.array([row["bars"] for row in episodes], dtype=int)
    observed = np.array([not row["right_censored"] for row in episodes], dtype=bool)
    survival = 1.0
    curve = []
    for time_value in sorted(set(durations)):
        at_risk = int((durations >= time_value).sum())
        events = int(((durations == time_value) & observed).sum())
        if at_risk and events:
            survival *= 1.0 - events / at_risk
        curve.append({"bars": int(time_value), "survival": round(survival, 6),
                      "at_risk": at_risk, "completed_events": events})
    km_median = next((row["bars"] for row in curve if row["survival"] <= 0.5), None)
    completed = durations[observed]
    maximum_duration = int(durations.max())
    survival_by_bar: dict[int, float] = {}
    last_survival = 1.0
    curve_by_bar = {row["bars"]: row["survival"] for row in curve}
    for age in range(1, maximum_duration + 1):
        if age in curve_by_bar:
            last_survival = curve_by_bar[age]
        survival_by_bar[age] = last_survival
    conditional_remaining = {}
    for age in (1, 3, 5, 10):
        at_risk = int((durations >= age).sum())
        survival_at_age = survival_by_bar.get(age, 0.0)
        restricted_remaining = (
            sum(survival_by_bar.get(future_age, 0.0)
                for future_age in range(age + 1, maximum_duration + 1)) / survival_at_age
            if at_risk >= 20 and survival_at_age > 0 else None
        )
        conditional_remaining[str(age)] = {
            "episodes_at_risk": at_risk,
            "restricted_mean_remaining_bars": (
                round(float(restricted_remaining), 3) if restricted_remaining is not None else None
            ),
            "truncation_bar": maximum_duration,
        }
    age_bands = []
    for label, lower, upper in (("1-3", 1, 3), ("4-6", 4, 6),
                                ("7-12", 7, 12), ("13+", 13, maximum_duration)):
        if lower > maximum_duration:
            continue
        at_risk = [row for row in episodes if row["bars"] >= lower]
        ends = [row for row in episodes if lower <= row["bars"] <= upper and not row["right_censored"]]
        reversals = [row for row in ends if row["end_reason"] == "opposite_state"]
        age_bands.append({
            "age_band_bars": label,
            "episodes_at_risk": len(at_risk),
            "completed_in_band": len(ends),
            "opposite_state_ends": len(reversals),
            "opposite_state_hazard": round(len(reversals) / len(at_risk), 6) if at_risk else None,
        })
    return {
        "episodes": len(episodes), "completed": int(observed.sum()),
        "right_censored": int((~observed).sum()),
        "completed_mean_bars_descriptive_only": round(float(completed.mean()), 3) if len(completed) else None,
        "completed_median_bars_descriptive_only": round(float(np.median(completed)), 3) if len(completed) else None,
        "duration_quantiles_all_observed_bars": {
            "q25": round(float(np.quantile(durations, 0.25)), 3),
            "q50": round(float(np.quantile(durations, 0.50)), 3),
            "q75": round(float(np.quantile(durations, 0.75)), 3),
            "q90": round(float(np.quantile(durations, 0.90)), 3),
        },
        "km_median_bars": km_median, "survival_curve": curve,
        "conditional_remaining_duration": conditional_remaining,
        "failure_frequency_by_trend_age": age_bands,
    }


def _retracement_bucket(fraction: float) -> str:
    if fraction < 0.0:
        return "EXTENSION"
    if fraction < 0.20:
        return "SHALLOW"
    if fraction < 0.30:
        return "ORDINARY"
    if fraction <= 0.50:
        return "REVERSAL_WARNING"
    return "DEEP_OR_INVALID"


def _outcome_for(frame: pd.DataFrame, index: int, direction: str, horizon: int,
                 event_id: str) -> OutcomeLabel:
    current = frame.iloc[index]
    future = frame.iloc[index + 1:index + 1 + horizon]
    censored = len(future) < horizon
    if future.empty or not math.isfinite(current.atr14) or current.atr14 <= 0:
        return OutcomeLabel(
            event_id=event_id, label_version="forward_outcome_v1", horizon_bars=horizon,
            horizon_end=pd.Timestamp(current.bar_end_utc).to_pydatetime(),
            signed_return_points=0.0, signed_return_atr=None,
            maximum_favorable_excursion_atr=None, maximum_adverse_excursion_atr=None,
            continuation_success=None, reversal_success=None, censored=True,
        )
    sign = 1 if direction == "BULLISH" else -1
    end_close = float(future.iloc[-1].close)
    signed_return = sign * (end_close - float(current.close))
    if direction == "BULLISH":
        favorable = future["high"].to_numpy() - float(current.close)
        adverse = float(current.close) - future["low"].to_numpy()
    else:
        favorable = float(current.close) - future["low"].to_numpy()
        adverse = future["high"].to_numpy() - float(current.close)
    atr = float(current.atr14)
    mfe, mae = float(np.max(favorable) / atr), float(np.max(adverse) / atr)
    favorable_hits = np.flatnonzero(favorable >= atr)
    adverse_hits = np.flatnonzero(adverse >= atr)
    first_favorable = int(favorable_hits[0]) if len(favorable_hits) else math.inf
    first_adverse = int(adverse_hits[0]) if len(adverse_hits) else math.inf
    return OutcomeLabel(
        event_id=event_id, label_version="forward_outcome_v1", horizon_bars=horizon,
        horizon_end=pd.Timestamp(future.iloc[-1].bar_end_utc).to_pydatetime(),
        signed_return_points=round(signed_return, 8),
        signed_return_atr=round(signed_return / atr, 8),
        maximum_favorable_excursion_atr=round(mfe, 8),
        maximum_adverse_excursion_atr=round(mae, 8),
        continuation_success=first_favorable < first_adverse,
        reversal_success=first_adverse < first_favorable,
        censored=censored,
    )


def retracement_events(frame: pd.DataFrame, product: str, timeframe: int,
                       spec: dict[str, Any]) -> tuple[list[ResearchEvent], list[OutcomeLabel]]:
    events: list[ResearchEvent] = []
    labels: list[OutcomeLabel] = []
    emitted_ids: set[str] = set()
    maximum_bars = int(spec["retracement"]["maximum_tracking_bars"][str(timeframe)])
    horizon = int(spec["retracement"]["outcome_horizon_bars"][str(timeframe)])
    for contract, raw in frame.groupby("selected_contract", sort=False):
        segment = raw.reset_index(drop=True)
        confirmed_highs: list[tuple[int, int, float]] = []
        confirmed_lows: list[tuple[int, int, float]] = []
        impulses: list[dict[str, Any]] = []
        for available_index, row in segment.iterrows():
            if math.isfinite(row.confirmed_high_price):
                source = int(row.confirmed_high_source_pos)
                confirmed_highs.append((available_index, source, float(row.confirmed_high_price)))
                origins = [pivot for pivot in confirmed_lows if pivot[1] < source]
                if origins and row.trend_state == "BULLISH" and math.isfinite(row.atr14):
                    origin = origins[-1]
                    size = float(row.confirmed_high_price) - origin[2]
                    if size >= float(row.atr14):
                        impulses.append({"direction": "BULLISH", "available": available_index,
                            "origin_source": origin[1], "origin": origin[2], "extreme": float(row.confirmed_high_price),
                            "extreme_source": source})
            if math.isfinite(row.confirmed_low_price):
                source = int(row.confirmed_low_source_pos)
                confirmed_lows.append((available_index, source, float(row.confirmed_low_price)))
                origins = [pivot for pivot in confirmed_highs if pivot[1] < source]
                if origins and row.trend_state == "BEARISH" and math.isfinite(row.atr14):
                    origin = origins[-1]
                    size = origin[2] - float(row.confirmed_low_price)
                    if size >= float(row.atr14):
                        impulses.append({"direction": "BEARISH", "available": available_index,
                            "origin_source": origin[1], "origin": origin[2], "extreme": float(row.confirmed_low_price),
                            "extreme_source": source})

        for impulse in impulses:
            direction = impulse["direction"]
            seen: set[str] = set()
            stop = min(len(segment), impulse["available"] + maximum_bars + 1)
            for index in range(impulse["available"] + 1, stop):
                row = segment.iloc[index]
                if direction == "BULLISH" and row.high > impulse["extreme"]:
                    impulse["extreme"], impulse["extreme_source"] = float(row.high), index
                    continue
                if direction == "BEARISH" and row.low < impulse["extreme"]:
                    impulse["extreme"], impulse["extreme_source"] = float(row.low), index
                    continue
                size = abs(impulse["extreme"] - impulse["origin"])
                if size <= 0:
                    break
                fraction = (
                    (impulse["extreme"] - float(row.close)) / size
                    if direction == "BULLISH"
                    else (float(row.close) - impulse["extreme"]) / size
                )
                bucket = _retracement_bucket(fraction)
                if bucket == "EXTENSION" or bucket in seen:
                    continue
                seen.add(bucket)
                opposing = (
                    direction == "BULLISH" and row.close < row.open
                ) or (
                    direction == "BEARISH" and row.close > row.open
                )
                abnormal_opposing = opposing and row.volume_state in {"ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"}
                origin_row = segment.iloc[impulse["origin_source"]]
                extreme_row = segment.iloc[impulse["extreme_source"]]
                structure_level = (
                    float(row.last_confirmed_low) if direction == "BULLISH" and math.isfinite(row.last_confirmed_low)
                    else float(row.last_confirmed_high) if direction == "BEARISH" and math.isfinite(row.last_confirmed_high)
                    else float(impulse["origin"])
                )
                flags = []
                if row.volume_state == "UNKNOWN":
                    flags.append("VOLUME_BASELINE_UNAVAILABLE")
                if row.roll_event:
                    flags.append("ROLL_TRANSITION_SESSION")
                event = ResearchEvent(
                    instrument=product, contract=str(contract), exchange="XCME",
                    timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
                    timeframe=TIMEFRAME_NAMES[timeframe], data_source="Massive futures REST API",
                    admission_status="ADMITTED_WITH_EXCLUSIONS", family="RETRACEMENT_BUCKET_ENTRY",
                    version="retracement_reversal_v1", parameters_sha256=spec["spec_sha256"],
                    event_start=pd.Timestamp(origin_row.bar_end_utc).to_pydatetime(),
                    formation_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(),
                    available_at=pd.Timestamp(row.bar_end_utc).to_pydatetime(), direction=direction,
                    price_boundaries={"impulse_origin": float(impulse["origin"]),
                        "causal_extreme": float(impulse["extreme"]), "structure_level": structure_level},
                    invalidation={"rule": "close beyond impulse origin", "price": float(impulse["origin"])},
                    required_history={"confirmed_pivot_bars": [2, 2], "volume_prior_sessions": 63},
                    feature_availability={"origin": origin_row.bar_end_utc.isoformat(),
                        "extreme": extreme_row.bar_end_utc.isoformat(), "event": row.bar_end_utc.isoformat()},
                    trend_state=f"{row.trend_state}:{row.trend_stage}", market_regime=row.market_regime,
                    evidence={"retracement_fraction": round(float(fraction), 8), "bucket": bucket,
                        "wick_retracement_fraction": round(float(
                            (impulse["extreme"] - row.low) / size if direction == "BULLISH"
                            else (row.high - impulse["extreme"]) / size), 8),
                        "volume_state": row.volume_state,
                        "relative_volume": None if not math.isfinite(row.relative_volume) else round(float(row.relative_volume), 8),
                        "opposing_candle": bool(opposing), "abnormal_opposing_volume": bool(abnormal_opposing),
                        "session_end_date": str(row.session_end_date), "bar_index": int(index)},
                    units={"prices": "index_points", "retracement_fraction": "fraction",
                        "relative_volume": "multiple_of_prior_same_slot_median"},
                    quality_flags=tuple(flags), research_labels=("development_only", bucket),
                )
                if event.event_id in emitted_ids:
                    continue
                emitted_ids.add(event.event_id)
                events.append(event)
                labels.append(_outcome_for(segment, index, direction, horizon, event.event_id))

                if bucket == "REVERSAL_WARNING" and abnormal_opposing:
                    confirmation_window = segment.iloc[index + 1:min(len(segment), index + 7)]
                    for confirmation_index, confirmation in confirmation_window.iterrows():
                        broken = (
                            direction == "BULLISH" and confirmation.close < structure_level
                        ) or (
                            direction == "BEARISH" and confirmation.close > structure_level
                        )
                        if not broken:
                            continue
                        confirmed = ResearchEvent(
                            instrument=product, contract=str(contract), exchange="XCME",
                            timezone="America/New_York", session_definition="RTH 09:30-16:00 ET",
                            timeframe=TIMEFRAME_NAMES[timeframe], data_source="Massive futures REST API",
                            admission_status="ADMITTED_WITH_EXCLUSIONS", family="CONFIRMED_REVERSAL",
                            version="retracement_reversal_v1", parameters_sha256=spec["spec_sha256"],
                            event_start=event.event_start,
                            formation_at=pd.Timestamp(confirmation.bar_end_utc).to_pydatetime(),
                            available_at=pd.Timestamp(confirmation.bar_end_utc).to_pydatetime(), direction=direction,
                            price_boundaries=event.price_boundaries,
                            invalidation={"rule": "close recovers beyond causal impulse extreme",
                                "price": float(impulse["extreme"])},
                            required_history=event.required_history,
                            feature_availability={**event.feature_availability,
                                "structural_confirmation": confirmation.bar_end_utc.isoformat()},
                            trend_state=f"{confirmation.trend_state}:{confirmation.trend_stage}",
                            market_regime=confirmation.market_regime,
                            evidence={"warning_event_id": event.event_id,
                                "warning_retracement_fraction": round(float(fraction), 8),
                                "warning_relative_volume": round(float(row.relative_volume), 8),
                                "structure_level": structure_level,
                                "confirmation_close": float(confirmation.close),
                                "session_end_date": str(confirmation.session_end_date),
                                "bar_index": int(confirmation_index)},
                            units=event.units, quality_flags=event.quality_flags,
                            research_labels=("development_only", "combined_confirmation"),
                        )
                        if confirmed.event_id not in emitted_ids:
                            emitted_ids.add(confirmed.event_id)
                            events.append(confirmed)
                            labels.append(_outcome_for(
                                segment, int(confirmation_index), direction, horizon, confirmed.event_id
                            ))
                        break
                if bucket == "DEEP_OR_INVALID" and fraction >= 1.0:
                    break
    return events, labels


def _wilson(successes: int, total: int) -> tuple[float | None, float | None]:
    if total <= 0:
        return None, None
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z*z/total
    center = (p + z*z/(2*total)) / denominator
    radius = z * math.sqrt((p*(1-p) + z*z/(4*total))/total) / denominator
    return round(center-radius, 6), round(center+radius, 6)


def summarize_retracements(events: list[ResearchEvent], labels: list[OutcomeLabel]) -> pd.DataFrame:
    label_map = {row.event_id: row for row in labels}
    rows = []
    for event in events:
        label = label_map[event.event_id]
        if label.censored:
            continue
        rows.append({
            "instrument": event.instrument, "timeframe": event.timeframe,
            "family": event.family, "bucket": event.evidence.get("bucket", "CONFIRMED_REVERSAL"),
            "volume_condition": (
                "ABNORMAL_OPPOSING" if event.evidence.get("abnormal_opposing_volume")
                else "NOT_ABNORMAL_OPPOSING"
            ) if event.family == "RETRACEMENT_BUCKET_ENTRY" else "COMBINED_CONFIRMATION",
            "session": event.evidence.get("session_end_date"),
            "signed_return_atr": label.signed_return_atr,
            "continuation_success": label.continuation_success,
            "reversal_success": label.reversal_success,
        })
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    summaries = []
    groups = ["instrument", "timeframe", "family", "bucket", "volume_condition"]
    rng = np.random.default_rng(1729)
    for key, group in frame.groupby(groups, dropna=False):
        total = len(group)
        reverse = int(group["reversal_success"].sum())
        continuation = int(group["continuation_success"].sum())
        reverse_interval = _wilson(reverse, total)
        continuation_interval = _wilson(continuation, total)
        session_means = group.groupby("session")["signed_return_atr"].mean().dropna().to_numpy()
        if len(session_means):
            draws = np.array([
                rng.choice(session_means, size=len(session_means), replace=True).mean()
                for _ in range(2000)
            ])
            mean_interval = [float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))]
        else:
            mean_interval = [None, None]
        summaries.append({
            **dict(zip(groups, key)), "events": total, "distinct_sessions": int(group.session.nunique()),
            "mean_signed_return_atr": round(float(group.signed_return_atr.mean()), 6),
            "mean_signed_return_atr_cluster_bootstrap_95": [
                None if value is None else round(value, 6) for value in mean_interval
            ],
            "continuation_rate": round(continuation/total, 6),
            "continuation_rate_wilson_95": list(continuation_interval),
            "reversal_rate": round(reverse/total, 6),
            "reversal_rate_wilson_95": list(reverse_interval),
            "evidence_status": "INSUFFICIENT_EVIDENCE" if total < 30 or group.session.nunique() < 20 else "DESCRIPTIVE_DEVELOPMENT_EVIDENCE",
        })
    return pd.DataFrame(summaries)


def run_stage1_price_research() -> dict[str, Any]:
    spec = build_stage1_spec()
    inventory = build_agent_inventory()
    all_trend_events: list[ResearchEvent] = []
    all_episodes: list[dict[str, Any]] = []
    all_retracement_events: list[ResearchEvent] = []
    all_labels: list[OutcomeLabel] = []
    volume_counts: list[dict[str, Any]] = []
    coverage: list[dict[str, Any]] = []

    for product in spec["instruments"]:
        minute = load_admitted_rth(product)
        data_path = NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz"
        data_sha256 = _sha256(data_path)
        for timeframe in spec["timeframes_minutes"]:
            checkpoint_path = REPORT_ROOT / "checkpoints" / f"{product}_{TIMEFRAME_NAMES[timeframe]}_v1.json.gz"
            checkpoint = _load_checkpoint(
                checkpoint_path, spec_sha256=spec["spec_sha256"], data_sha256=data_sha256
            )
            if checkpoint is None:
                bars = resample_rth(minute, timeframe)
                bars = add_volume_states(bars, spec["volume"]["baseline_sessions"])
                bars = add_trend_features(bars, spec)
                trend_rows = trend_events(bars, product, timeframe, spec)
                episodes = trend_episodes(bars, product, timeframe)
                retracement_rows, labels = retracement_events(bars, product, timeframe, spec)
                timeframe_volume_counts = [
                    {"instrument": product, "timeframe": TIMEFRAME_NAMES[timeframe],
                     "volume_state": state, "bars": int(count)}
                    for state, count in bars["volume_state"].value_counts().items()
                ]
                timeframe_coverage = {
                    "instrument": product, "timeframe": TIMEFRAME_NAMES[timeframe],
                    "bars": len(bars), "sessions": int(bars.session_end_date.nunique()),
                    "contracts": int(bars.selected_contract.nunique()),
                    "first_bar": bars.bar_start_utc.min().isoformat(),
                    "last_bar": bars.bar_end_utc.max().isoformat(),
                    "ema200_available_bars": int(bars.ema200.notna().sum()),
                    "volume_baseline_available_bars": int((bars.volume_state != "UNKNOWN").sum()),
                }
                _save_checkpoint(checkpoint_path, {
                    "checkpoint_version": CHECKPOINT_VERSION,
                    "spec_sha256": spec["spec_sha256"], "data_sha256": data_sha256,
                    "trend_events": [row.to_dict() for row in trend_rows],
                    "episodes": episodes,
                    "retracement_events": [row.to_dict() for row in retracement_rows],
                    "labels": [row.to_dict() for row in labels],
                    "volume_counts": timeframe_volume_counts, "coverage": timeframe_coverage,
                })
                print(f"✅ checkpointed {product} {TIMEFRAME_NAMES[timeframe]}", flush=True)
            else:
                trend_rows = [_event_from_dict(row) for row in checkpoint["trend_events"]]
                episodes = checkpoint["episodes"]
                retracement_rows = [_event_from_dict(row) for row in checkpoint["retracement_events"]]
                labels = [_label_from_dict(row) for row in checkpoint["labels"]]
                timeframe_volume_counts = checkpoint["volume_counts"]
                timeframe_coverage = checkpoint["coverage"]
                print(f"♻️ reused checkpoint {product} {TIMEFRAME_NAMES[timeframe]}", flush=True)
            all_trend_events.extend(trend_rows)
            all_episodes.extend(episodes)
            all_retracement_events.extend(retracement_rows)
            all_labels.extend(labels)
            volume_counts.extend(timeframe_volume_counts)
            coverage.append(timeframe_coverage)

    unique_retracements = {row.event_id: row for row in all_retracement_events}
    unique_labels = {row.event_id: row for row in all_labels}
    all_retracement_events = list(unique_retracements.values())
    all_labels = [unique_labels[event.event_id] for event in all_retracement_events]
    episodes_frame = pd.DataFrame(all_episodes)
    trend_summary: list[dict[str, Any]] = []
    if not episodes_frame.empty:
        for (product, timeframe, direction), group in episodes_frame.groupby(
            ["product", "timeframe", "direction"], dropna=False
        ):
            summary = kaplan_meier_summary(group.to_dict("records"))
            summary.update({
                "instrument": product, "timeframe": timeframe, "direction": direction,
                "median_max_retracement_atr": round(float(group.max_retracement_atr.median()), 6),
                "mean_directional_return_points": round(float(group.directional_return_points.mean()), 6),
                "opposite_state_end_rate": round(float((group.end_reason == "opposite_state").mean()), 6),
            })
            trend_summary.append(summary)
    retracement_summary = summarize_retracements(all_retracement_events, all_labels)

    paths = {
        "spec": REPORT_ROOT / "stage1_spec.json",
        "inventory": REPORT_ROOT / "agent_inventory.json",
        "trend_events": REPORT_ROOT / "a_trend_lifecycle/v1/events.jsonl.gz",
        "trend_episodes": REPORT_ROOT / "a_trend_lifecycle/v1/episodes.csv",
        "trend_summary": REPORT_ROOT / "a_trend_lifecycle/v1/summary.json",
        "retracement_events": REPORT_ROOT / "b_retracement_reversal/v1/events.jsonl.gz",
        "outcome_labels": REPORT_ROOT / "b_retracement_reversal/v1/outcome_labels.jsonl.gz",
        "retracement_summary": REPORT_ROOT / "b_retracement_reversal/v1/summary.csv",
        "volume_counts": REPORT_ROOT / "c_volume_intelligence/v1/state_counts.csv",
        "coverage": REPORT_ROOT / "i_research_integration/v1/coverage.csv",
    }
    _write_json(paths["spec"], spec)
    _write_json(paths["inventory"], inventory)
    _write_jsonl(paths["trend_events"], [row.to_dict() for row in all_trend_events])
    paths["trend_episodes"].parent.mkdir(parents=True, exist_ok=True)
    episodes_frame.to_csv(paths["trend_episodes"], index=False)
    _write_json(paths["trend_summary"], trend_summary)
    _write_jsonl(paths["retracement_events"], [row.to_dict() for row in all_retracement_events])
    _write_jsonl(paths["outcome_labels"], [row.to_dict() for row in all_labels])
    paths["retracement_summary"].parent.mkdir(parents=True, exist_ok=True)
    retracement_summary.to_csv(paths["retracement_summary"], index=False)
    paths["volume_counts"].parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(volume_counts).to_csv(paths["volume_counts"], index=False)
    paths["coverage"].parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(coverage).to_csv(paths["coverage"], index=False)
    manifest = {
        "schema_version": "advanced_price_action_stage1_manifest_v1",
        "spec_sha256": spec["spec_sha256"],
        "evidence_scope": "development only; validation and holdout sealed",
        "counts": {"trend_events": len(all_trend_events), "trend_episodes": len(all_episodes),
            "retracement_events": len(all_retracement_events), "outcome_labels": len(all_labels)},
        "coverage": coverage,
        "files": [
            {"path": str(path.relative_to(ROOT)), "sha256": _sha256(path), "bytes": path.stat().st_size}
            for path in paths.values()
        ],
        "broker_execution_enabled": False,
    }
    _write_json(REPORT_ROOT / "stage1_manifest.json", manifest)
    return {"spec": spec, "inventory": inventory, "trend_summary": trend_summary,
        "retracement_summary": retracement_summary.to_dict("records"), "manifest": manifest}


if __name__ == "__main__":
    result = run_stage1_price_research()
    print(json.dumps({
        "spec_sha256": result["spec"]["spec_sha256"],
        "counts": result["manifest"]["counts"],
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }, indent=2))
