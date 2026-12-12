"""Shared causal feature cache and statistical helpers for Stages 2–4."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import (
    REPORT_ROOT, add_trend_features, add_volume_states, load_admitted_rth, resample_rth,
)
from src.research.advanced_price_action.stage234_spec import build_stage234_spec


CHECKPOINT_ROOT = REPORT_ROOT / "checkpoints/stage234"
ET = "America/New_York"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _session_levels(minute: pd.DataFrame) -> pd.DataFrame:
    sessions = []
    for session, group in minute.groupby("session_end_date", sort=True):
        opening = group.loc[
            (group.bar_start_et.dt.hour == 9) & group.bar_start_et.dt.minute.between(30, 44)
        ]
        sessions.append({
            "session_end_date": str(session),
            "session_high": float(group.high.max()),
            "session_low": float(group.low.min()),
            "opening_range_high": float(opening.high.max()) if len(opening) == 15 else math.nan,
            "opening_range_low": float(opening.low.min()) if len(opening) == 15 else math.nan,
        })
    result = pd.DataFrame(sessions)
    result["previous_session_high"] = result.session_high.shift(1)
    result["previous_session_low"] = result.session_low.shift(1)
    return result


def _context_frame(minute: pd.DataFrame, minutes: int, spec: dict[str, Any]) -> pd.DataFrame:
    context = add_trend_features(
        add_volume_states(resample_rth(minute, minutes), spec["volume"]["baseline_sessions"]),
        spec,
    )
    return context[[
        "selected_contract", "bar_end_utc", "trend_state", "trend_stage",
        "last_confirmed_high", "last_confirmed_low", "ema20", "ema50", "ema200",
    ]].rename(columns={
        column: f"{minutes}m_{column}" for column in (
            "trend_state", "trend_stage", "last_confirmed_high", "last_confirmed_low",
            "ema20", "ema50", "ema200",
        )
    })


def build_feature_frame(product: str, minutes: int = 5, *, force: bool = False) -> pd.DataFrame:
    spec = build_stage234_spec()
    source_path = ROOT / f"data/futures/massive/normalized/{product}_continuous_unadjusted_1min.csv.gz"
    checkpoint = CHECKPOINT_ROOT / f"{product}_{minutes}m_features_v1.pkl.gz"
    metadata_path = CHECKPOINT_ROOT / f"{product}_{minutes}m_features_v1.json"
    expected = {"spec_sha256": spec["spec_sha256"], "source_sha256": sha256(source_path)}
    if not force and checkpoint.exists() and metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if all(metadata.get(key) == value for key, value in expected.items()):
            return pd.read_pickle(checkpoint, compression="gzip")

    minute = load_admitted_rth(product)
    frame = add_trend_features(
        add_volume_states(resample_rth(minute, minutes), spec["volume"]["baseline_sessions"]),
        spec,
    )
    levels = _session_levels(minute)
    frame = frame.merge(levels, on="session_end_date", how="left", validate="many_to_one")
    frame["typical_price"] = (frame.high + frame.low + frame.close) / 3.0
    frame["session_cumulative_pv"] = (frame.typical_price * frame.volume).groupby(
        frame.session_end_date
    ).cumsum()
    frame["session_cumulative_volume"] = frame.volume.groupby(frame.session_end_date).cumsum()
    frame["session_vwap"] = frame.session_cumulative_pv / frame.session_cumulative_volume.replace(0, np.nan)
    clock = frame.bar_end_et.dt.hour * 60 + frame.bar_end_et.dt.minute
    before_opening_complete = clock < 585
    frame.loc[before_opening_complete, ["opening_range_high", "opening_range_low"]] = np.nan
    frame["previous_close"] = frame.groupby("selected_contract").close.shift(1)
    frame["session_bar_number"] = frame.groupby("session_end_date").cumcount() + 1
    frame["clock_bin_30m"] = ((clock - 570) // 30).astype(int)

    if minutes == 5:
        for context_minutes in spec["context_timeframes_minutes"]:
            context = _context_frame(minute, context_minutes, spec)
            frame = pd.merge_asof(
                frame.sort_values("bar_end_utc"), context.sort_values("bar_end_utc"),
                on="bar_end_utc", by="selected_contract", direction="backward",
                allow_exact_matches=True,
            )
    frame = frame.sort_values("bar_end_utc", kind="stable").reset_index(drop=True)
    CHECKPOINT_ROOT.mkdir(parents=True, exist_ok=True)
    frame.to_pickle(checkpoint, compression="gzip")
    write_json(metadata_path, {**expected, "rows": len(frame), "sessions": int(frame.session_end_date.nunique()),
                               "first": frame.bar_start_utc.min().isoformat(),
                               "last": frame.bar_end_utc.max().isoformat()})
    return frame


def directional_outcome(
    frame: pd.DataFrame, index: int, direction: str, horizon: int,
) -> dict[str, Any]:
    current = frame.iloc[index]
    same_session = frame.loc[
        (frame.index > index)
        & (frame.session_end_date == current.session_end_date)
        & (frame.selected_contract == current.selected_contract)
    ].head(horizon)
    censored = len(same_session) < horizon
    if same_session.empty or not math.isfinite(float(current.atr14)) or current.atr14 <= 0:
        return {"censored": True, "horizon_bars": horizon, "signed_return_atr": None,
                "mfe_atr": None, "mae_atr": None, "directional_success": None}
    sign = 1 if direction == "BULLISH" else -1
    start = float(current.close)
    if direction == "BULLISH":
        favorable = same_session.high.to_numpy() - start
        adverse = start - same_session.low.to_numpy()
    else:
        favorable = start - same_session.low.to_numpy()
        adverse = same_session.high.to_numpy() - start
    atr = float(current.atr14)
    favorable_hits = np.flatnonzero(favorable >= atr)
    adverse_hits = np.flatnonzero(adverse >= atr)
    first_favorable = int(favorable_hits[0]) if len(favorable_hits) else math.inf
    first_adverse = int(adverse_hits[0]) if len(adverse_hits) else math.inf
    return {
        "censored": censored,
        "horizon_bars": horizon,
        "horizon_end": pd.Timestamp(same_session.iloc[-1].bar_end_utc).isoformat(),
        "signed_return_atr": round(sign * (float(same_session.iloc[-1].close) - start) / atr, 8),
        "mfe_atr": round(float(np.max(favorable) / atr), 8),
        "mae_atr": round(float(np.max(adverse) / atr), 8),
        "directional_success": first_favorable < first_adverse,
    }


def wilson(successes: int, total: int) -> list[float | None]:
    if total <= 0:
        return [None, None]
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return [round(center - radius, 6), round(center + radius, 6)]


def cluster_difference(
    left: pd.DataFrame, right: pd.DataFrame, metric: str, *, seed: int = 2341,
    draws: int = 2_000,
) -> dict[str, Any]:
    observed = float(left[metric].mean() - right[metric].mean())
    sessions = np.array(sorted(set(left.session) | set(right.session)))
    index = {session: position for position, session in enumerate(sessions)}
    arrays = []
    for group in (left, right):
        sums, counts = np.zeros(len(sessions)), np.zeros(len(sessions))
        for session, rows in group.groupby("session"):
            position = index[session]
            sums[position], counts[position] = float(rows[metric].sum()), len(rows)
        arrays.append((sums, counts))
    rng = np.random.default_rng(seed)
    sampled = rng.integers(0, len(sessions), size=(draws, len(sessions)))
    (left_sum, left_count), (right_sum, right_count) = arrays
    left_den = left_count[sampled].sum(axis=1)
    right_den = right_count[sampled].sum(axis=1)
    valid = (left_den > 0) & (right_den > 0)
    values = (left_sum[sampled].sum(axis=1)[valid] / left_den[valid]
              - right_sum[sampled].sum(axis=1)[valid] / right_den[valid])
    below = (np.count_nonzero(values <= 0) + 1) / (len(values) + 1)
    above = (np.count_nonzero(values >= 0) + 1) / (len(values) + 1)
    return {
        "difference": round(observed, 8),
        "cluster_bootstrap_ci95": [round(float(np.quantile(values, .025)), 8),
                                   round(float(np.quantile(values, .975)), 8)],
        "bootstrap_sign_p": round(min(1.0, 2 * min(below, above)), 8),
    }


def apply_holm(rows: list[dict[str, Any]], alpha: float = 0.05) -> None:
    valid = sorted(
        ((index, row["bootstrap_sign_p"]) for index, row in enumerate(rows)
         if row.get("bootstrap_sign_p") is not None), key=lambda pair: pair[1]
    )
    previous, total = 0.0, len(valid)
    for rank, (index, raw) in enumerate(valid):
        adjusted = min(1.0, max(previous, raw * (total - rank)))
        rows[index]["holm_adjusted_p"] = round(adjusted, 8)
        previous = adjusted
    for row in rows:
        row.setdefault("holm_adjusted_p", None)
        row["survives_holm_and_sample_gate"] = bool(
            row.get("minimum_sample_met") and row["holm_adjusted_p"] is not None
            and row["holm_adjusted_p"] < alpha
        )

