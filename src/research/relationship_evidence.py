"""Source-bounded, observational market-relationship evidence.

This module intentionally does *not* answer "what causes this stock to move?".
It builds a reproducible research packet from checksum-pinned daily-close files
that were already saved on disk.  Four concepts remain separate throughout:

* structural exposures are sourced assertions (for example, index membership),
* contemporaneous correlation is same-window price co-movement,
* lead/lag is a multiple-testing-adjusted exploratory hypothesis, and
* causality is not established by any calculation in this module.

No fetcher is imported and no network fallback exists.  A caller must provide
an explicit, timezone-aware ``as_of`` timestamp plus the expected SHA-256 for
every input.  Inputs containing a daily bar that was not complete at ``as_of``
are rejected instead of silently truncated.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import math
import platform
import re
import sys
import zoneinfo
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from src.utils import market_session as market_session_policy


last_expected_trading_day = market_session_policy.last_expected_trading_day


SCHEMA_VERSION = "relationship_evidence_v2"
METHOD_VERSION = "saved_nonoverlapping_close_associations_v2"
REGIME_POLICY_VERSION = "causal_close_trend_expanding_vol_v1"
MULTIPLE_TESTING_METHOD = "holm_bonferroni"
DEFAULT_HORIZONS = (1, 5, 20)
DEFAULT_LAGS = (1, 2, 3)
DEFAULT_REGIMES = ("all", "bull", "bear", "sideways", "high_volatility")
DEFAULT_MIN_SAMPLES = 30
DEFAULT_ALPHA = 0.05
MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_TOTAL_INPUT_BYTES = 64 * 1024 * 1024
MAX_CANDIDATES = 12
MAX_DAILY_ROWS = 20_000
MAX_HYPOTHESIS_RECORDS = 720
MAX_INFERENTIAL_FAMILY_SIZE = 50
MAX_INFERENCE_OBSERVATIONS = 2_000
DEPENDENCE_RESAMPLES = 999
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9.^=\-]{1,20}$")
_STRUCTURAL_TYPES = {
    "constituent_of",
    "index_membership",
    "sector_membership",
    "industry_membership",
    "fund_weight",
    "leveraged_reference",
    "supplier_customer",
    "customer_revenue_exposure",
    "competitor_peer",
}


def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _parse_as_of(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("as_of must be a valid timezone-aware datetime") from exc
    else:
        raise ValueError("as_of must be an explicit timezone-aware datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("as_of must include a timezone offset")
    return parsed


def _parse_timestamp(value: Any, *, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a valid timezone-aware datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label} must include a timezone offset")
    return parsed


def _symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"invalid market symbol: {value!r}")
    return symbol


def _preflight_bounded_file(
    descriptor: Mapping[str, Any],
    *,
    allowed_root: Path,
    label: str,
    maximum_bytes: int,
) -> tuple[Path, int]:
    if not isinstance(descriptor, Mapping):
        raise ValueError(f"{label} descriptor must be a mapping")
    raw_path = str(descriptor.get("path") or "").strip()
    if not raw_path:
        raise ValueError(f"{label} requires a path")
    path = Path(raw_path).resolve()
    root = allowed_root.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{label} is outside the allowed input root")
    if not path.is_file():
        raise ValueError(f"{label} does not exist")
    try:
        declared_size = path.stat().st_size
    except OSError as exc:
        raise ValueError(f"{label} cannot be inspected") from exc
    if declared_size > maximum_bytes:
        raise ValueError(f"{label} exceeds the size budget")
    return path, declared_size


def _bounded_verified_bytes(
    descriptor: Mapping[str, Any],
    *,
    allowed_root: Path,
    label: str,
    maximum_bytes: int,
) -> tuple[Path, bytes, str]:
    path, declared_size = _preflight_bounded_file(
        descriptor,
        allowed_root=allowed_root,
        label=label,
        maximum_bytes=maximum_bytes,
    )
    expected_sha = str(descriptor.get("sha256") or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected_sha):
        raise ValueError(f"{label} requires a full expected SHA-256")
    with path.open("rb") as stream:
        payload = stream.read(maximum_bytes + 1)
    if len(payload) > maximum_bytes or len(payload) != declared_size:
        raise ValueError(f"{label} exceeds or changed during the bounded read")
    observed_sha = hashlib.sha256(payload).hexdigest()
    if observed_sha != expected_sha:
        raise ValueError(f"{label} checksum mismatch")
    return path, payload, observed_sha


def _strict_json_object(payload: bytes, *, label: str) -> Dict[str, Any]:
    def reject_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant: {value}")

    def unique_pairs(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(
            payload,
            parse_constant=reject_constant,
            object_pairs_hook=unique_pairs,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{label} is not strict JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def _verified_price_manifest(
    symbol: str,
    descriptor: Mapping[str, Any],
    *,
    snapshot_path: Path,
    snapshot_sha256: str,
    allowed_root: Path,
    as_of: datetime,
    maximum_bytes: int,
) -> tuple[datetime, Dict[str, Any]]:
    manifest_descriptor = {
        "path": descriptor.get("manifest_path"),
        "sha256": descriptor.get("manifest_sha256"),
    }
    manifest_path, manifest_bytes, manifest_sha = _bounded_verified_bytes(
        manifest_descriptor,
        allowed_root=allowed_root,
        label=f"{symbol} price provenance manifest",
        maximum_bytes=maximum_bytes,
    )
    manifest = _strict_json_object(
        manifest_bytes, label=f"{symbol} price provenance manifest"
    )
    snapshot = manifest.get("input_snapshot")
    provenance = manifest.get("data_provenance")
    if not isinstance(snapshot, Mapping) or not isinstance(provenance, Mapping):
        raise ValueError(f"{symbol} provenance manifest is missing snapshot bindings")
    raw_snapshot_path = Path(str(snapshot.get("path") or ""))
    manifest_snapshot_path = (
        raw_snapshot_path.resolve()
        if raw_snapshot_path.is_absolute()
        else (allowed_root / raw_snapshot_path).resolve()
    )
    if (
        manifest_snapshot_path != snapshot_path
        or str(snapshot.get("sha256") or "").lower() != snapshot_sha256
    ):
        raise ValueError(f"{symbol} provenance manifest does not bind the snapshot")
    provenance_key = f"{symbol}:1d"
    row = provenance.get(provenance_key)
    if not isinstance(row, Mapping):
        raise ValueError(
            f"{symbol} provenance manifest does not bind the requested instrument"
        )
    timestamp_values = {
        "bar_completeness_checked_at": row.get("bar_completeness_checked_at"),
        "fetched_at": manifest.get("fetched_at"),
        "updated_at": manifest.get("updated_at"),
    }
    parsed_timestamps: Dict[str, datetime] = {}
    for timestamp_name, raw_value in timestamp_values.items():
        if raw_value is None or not str(raw_value).strip():
            continue
        parsed = _parse_timestamp(
            raw_value, label=f"{symbol} provenance {timestamp_name}"
        )
        if parsed > as_of:
            raise ValueError(
                f"{symbol} provenance {timestamp_name} was recorded after as_of"
            )
        parsed_timestamps[timestamp_name] = parsed
    if not parsed_timestamps:
        raise ValueError(f"{symbol} provenance manifest has no observation timestamp")
    fetched_at = parsed_timestamps.get("fetched_at")
    updated_at = parsed_timestamps.get("updated_at")
    if fetched_at is not None and updated_at is not None and updated_at < fetched_at:
        raise ValueError(f"{symbol} provenance updated_at precedes fetched_at")
    # The snapshot cannot be considered observed before the latest relevant
    # provenance event.  Taking the maximum prevents an earlier bar-check time
    # from masking a manifest that was fetched or updated after the cutoff.
    observed_at = max(parsed_timestamps.values())
    supplied_observed = descriptor.get("observed_at")
    if supplied_observed is not None:
        supplied = _parse_timestamp(
            supplied_observed, label=f"{symbol} descriptor observed_at"
        )
        if supplied != observed_at:
            raise ValueError(
                f"{symbol} descriptor observation time does not match its manifest"
            )
    return observed_at, {
        "manifest_path": str(manifest_path),
        "manifest_sha256": manifest_sha,
        "manifest_bytes": len(manifest_bytes),
        "provenance_key": provenance_key,
        "manifest_timestamps": {
            key: value.isoformat() for key, value in sorted(parsed_timestamps.items())
        },
    }


def _close_column(frame: pd.DataFrame) -> str:
    matches = [column for column in frame.columns if str(column).strip().lower() == "close"]
    if len(matches) != 1:
        raise ValueError("OHLCV snapshot must contain exactly one Close column")
    return str(matches[0])


def _load_price_snapshot(
    symbol: str,
    descriptor: Mapping[str, Any],
    *,
    allowed_root: Path,
    as_of: datetime,
    maximum_bytes: int,
) -> tuple[pd.Series, Dict[str, Any]]:
    path, payload, observed_sha = _bounded_verified_bytes(
        descriptor,
        allowed_root=allowed_root,
        label=f"{symbol} price snapshot",
        maximum_bytes=maximum_bytes,
    )
    observed_at, manifest_binding = _verified_price_manifest(
        symbol,
        descriptor,
        snapshot_path=path,
        snapshot_sha256=observed_sha,
        allowed_root=allowed_root,
        as_of=as_of,
        maximum_bytes=maximum_bytes,
    )
    if observed_at > as_of:
        raise ValueError(f"{symbol} price snapshot was observed after as_of")
    try:
        frame = pd.read_csv(io.BytesIO(payload), index_col=0, float_precision="round_trip")
    except (UnicodeDecodeError, pd.errors.ParserError) as exc:
        raise ValueError(f"{symbol} snapshot is not valid CSV") from exc
    if frame.empty:
        raise ValueError(f"{symbol} snapshot is empty")
    if len(frame) > MAX_DAILY_ROWS:
        raise ValueError(f"{symbol} snapshot exceeds the daily-row budget")
    try:
        index = pd.to_datetime(frame.index, utc=True, errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{symbol} snapshot index is not datetime-like") from exc
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError(f"{symbol} snapshot index must be unique and chronological")
    session_dates = pd.Index(index.date)
    if session_dates.has_duplicates:
        raise ValueError(f"{symbol} snapshot must contain at most one daily bar per session")
    complete_when_observed = last_expected_trading_day(observed_at)
    if session_dates[-1] > complete_when_observed:
        raise ValueError(
            f"{symbol} snapshot included an incomplete daily bar when it was observed"
        )
    complete_through = last_expected_trading_day(as_of)
    if session_dates[-1] > complete_through:
        raise ValueError(
            f"{symbol} snapshot includes a daily bar after the latest normal completed session"
        )
    column = _close_column(frame)
    close = pd.to_numeric(frame[column], errors="coerce").astype(float)
    close.index = index
    values = close.to_numpy(dtype=float)
    if not np.isfinite(values).all() or bool((close <= 0).any()):
        raise ValueError(f"{symbol} Close contains non-finite or non-positive values")
    binding = {
        "symbol": symbol,
        "path": str(path),
        "sha256": observed_sha,
        "observed_at": observed_at.isoformat(),
        "bytes": len(payload),
        "rows": int(len(close)),
        "first_session": str(session_dates[0]),
        "last_session": str(session_dates[-1]),
        "complete_through_policy_date": complete_through.isoformat(),
        "complete_when_observed_policy_date": complete_when_observed.isoformat(),
        "age_days_at_as_of": round((as_of - observed_at).total_seconds() / 86400, 6),
        **manifest_binding,
    }
    return close.rename(symbol), binding


def _causal_regime_features(close: pd.Series) -> pd.DataFrame:
    """Features at a close use that close and earlier observations only."""
    returns = close.pct_change(fill_method=None)
    ema20 = close.ewm(span=20, adjust=False, min_periods=20).mean()
    ema50 = close.ewm(span=50, adjust=False, min_periods=50).mean()
    realized_vol20 = returns.rolling(20, min_periods=20).std(ddof=1) * math.sqrt(252)
    # Threshold uses only volatility observations available before the current
    # close.  This avoids a full-sample median leaking future volatility.
    prior_expanding_median = realized_vol20.expanding(min_periods=60).median().shift(1)

    trend = pd.Series("unmeasured", index=close.index, dtype="object")
    warmed = ema20.notna() & ema50.notna()
    trend.loc[warmed & (close > ema50) & (ema20 > ema50)] = "bull"
    trend.loc[warmed & (close < ema50) & (ema20 < ema50)] = "bear"
    trend.loc[warmed & ~trend.isin(("bull", "bear"))] = "sideways"
    high_volatility = realized_vol20.gt(prior_expanding_median) & prior_expanding_median.notna()
    return pd.DataFrame(
        {
            "trend_regime": trend,
            "realized_vol20": realized_vol20,
            "prior_expanding_vol_median": prior_expanding_median,
            "high_volatility": high_volatility,
        },
        index=close.index,
    )


def _regime_mask(features: pd.DataFrame, regime: str) -> pd.Series:
    if regime == "all":
        return pd.Series(True, index=features.index)
    if regime == "high_volatility":
        return features["high_volatility"].fillna(False).astype(bool)
    return features["trend_regime"].eq(regime)


def _finite_pairs(x: Iterable[float], y: Iterable[float]) -> tuple[np.ndarray, np.ndarray]:
    xa = np.asarray(list(x), dtype=float)
    ya = np.asarray(list(y), dtype=float)
    valid = np.isfinite(xa) & np.isfinite(ya)
    return xa[valid], ya[valid]


def _pearson_value(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 3:
        return None
    x_scale = float(np.std(x, ddof=1))
    y_scale = float(np.std(y, ddof=1))
    if not math.isfinite(x_scale) or not math.isfinite(y_scale):
        return None
    tolerance = np.finfo(float).eps * 100
    if x_scale <= tolerance or y_scale <= tolerance:
        return None
    value = float(np.corrcoef(x, y)[0, 1])
    return value if math.isfinite(value) else None


def _dependence_seed(x: np.ndarray, y: np.ndarray) -> int:
    digest = hashlib.sha256()
    digest.update(np.asarray(x, dtype="<f8").tobytes())
    digest.update(b"|")
    digest.update(np.asarray(y, dtype="<f8").tobytes())
    return int.from_bytes(digest.digest()[:8], "big", signed=False)


def _moving_block_indices(
    rng: np.random.Generator, n: int, block_length: int
) -> np.ndarray:
    block_count = math.ceil(n / block_length)
    starts = rng.integers(0, n, size=block_count)
    offsets = np.arange(block_length)
    return ((starts[:, None] + offsets[None, :]) % n).reshape(-1)[:n]


def _family_inference_policy(family_size: int, *, alpha: float) -> Dict[str, Any]:
    minimum_raw_p = 1.0 / (DEPENDENCE_RESAMPLES + 1)
    minimum_holm_p = min(1.0, family_size * minimum_raw_p)
    reasons: list[str] = []
    if family_size > MAX_INFERENTIAL_FAMILY_SIZE:
        reasons.append("family_exceeds_bounded_inference_limit")
    if minimum_holm_p > alpha:
        reasons.append("permutation_resolution_insufficient_for_holm_alpha")
    return {
        "planned_family_size": family_size,
        "resamples": DEPENDENCE_RESAMPLES,
        "minimum_attainable_raw_p": float(f"{minimum_raw_p:.12g}"),
        "minimum_attainable_holm_p": float(f"{minimum_holm_p:.12g}"),
        "maximum_inferential_family_size": MAX_INFERENTIAL_FAMILY_SIZE,
        "inference_supported": not reasons,
        "withheld_reasons": reasons,
    }


def _regime_sequence_shape(positions: np.ndarray) -> tuple[bool, int]:
    if len(positions) == 0:
        return False, 0
    if len(positions) == 1:
        return True, 1
    breaks = int(np.count_nonzero(np.diff(positions) != 1))
    return breaks == 0, breaks + 1


def _inference_decision(
    *,
    sample_size: int,
    min_samples: int,
    regime_sequence_contiguous: bool,
    family_policy: Mapping[str, Any],
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if sample_size < min_samples:
        reasons.append("sample_ineligible")
    if sample_size > MAX_INFERENCE_OBSERVATIONS:
        reasons.append("sample_exceeds_bounded_resampling_limit")
    if not regime_sequence_contiguous:
        reasons.append("discontinuous_regime_requires_episode_aware_inference")
    if not bool(family_policy.get("inference_supported")):
        reasons.extend(str(value) for value in family_policy.get("withheld_reasons") or [])
    return not reasons, reasons


def _correlation(
    x: Iterable[float], y: Iterable[float], *, infer: bool = True
) -> Dict[str, Any]:
    xa, ya = _finite_pairs(x, y)
    n = int(len(xa))
    correlation = _pearson_value(xa, ya)
    if correlation is None:
        return {
            "n": n,
            "pearson_r": None,
            "p_value": None,
            "ci95": [None, None],
            "inference_method": "unavailable_degenerate_or_too_small",
            "block_length": None,
            "resamples": 0,
        }
    if not infer or n < 10:
        return {
            "n": n,
            "pearson_r": round(correlation, 8),
            "p_value": None,
            "ci95": [None, None],
            "inference_method": "descriptive_only",
            "block_length": None,
            "resamples": 0,
        }

    block_length = max(2, min(n // 3, int(round(n ** (1 / 3)))))
    rng = np.random.default_rng(_dependence_seed(xa, ya))
    bootstrap: list[float] = []
    for _ in range(DEPENDENCE_RESAMPLES):
        indices = _moving_block_indices(rng, n, block_length)
        value = _pearson_value(xa[indices], ya[indices])
        if value is not None:
            bootstrap.append(value)
    if bootstrap:
        low, high = np.quantile(np.asarray(bootstrap), [0.025, 0.975])
        ci = [round(float(low), 8), round(float(high), 8)]
    else:
        ci = [None, None]

    blocks = [
        np.arange(start, min(start + block_length, n))
        for start in range(0, n, block_length)
    ]
    extreme = 0
    valid_null = 0
    base_order = np.arange(len(blocks))
    for _ in range(DEPENDENCE_RESAMPLES):
        order = rng.permutation(base_order)
        if len(order) > 1 and np.array_equal(order, base_order):
            order = np.roll(order, 1)
        permuted = np.concatenate([blocks[int(index)] for index in order])
        null_value = _pearson_value(xa, ya[permuted])
        if null_value is None:
            continue
        valid_null += 1
        if abs(null_value) >= abs(correlation):
            extreme += 1
    p_value = (extreme + 1) / (valid_null + 1) if valid_null else None
    return {
        "n": n,
        "pearson_r": round(correlation, 8),
        "p_value": float(f"{p_value:.12g}") if p_value is not None else None,
        "ci95": ci,
        "inference_method": "moving_block_bootstrap_ci_and_block_permutation_null",
        "block_length": block_length,
        "resamples": DEPENDENCE_RESAMPLES,
    }


def _beta(target: Iterable[float], candidate: Iterable[float]) -> float | None:
    ya, xa = _finite_pairs(target, candidate)
    if len(xa) < 3:
        return None
    variance = float(np.var(xa, ddof=1))
    if variance <= 0:
        return None
    covariance = float(np.cov(ya, xa, ddof=1)[0, 1])
    value = covariance / variance
    return round(value, 8) if math.isfinite(value) else None


def _residuals(values: Iterable[float], control: Iterable[float]) -> np.ndarray | None:
    y, x = _finite_pairs(values, control)
    if len(y) < 3 or float(np.std(x)) == 0.0:
        return None
    design = np.column_stack((np.ones(len(x)), x))
    coefficients, *_ = np.linalg.lstsq(design, y, rcond=None)
    residual = y - design @ coefficients
    original_scale = float(np.std(y, ddof=1))
    residual_scale = float(np.std(residual, ddof=1))
    tolerance = max(1e-12, original_scale * 1e-8)
    if not math.isfinite(residual_scale) or residual_scale <= tolerance:
        return None
    return residual


def _primary_association(
    candidate: Sequence[float],
    target: Sequence[float],
    *,
    candidate_control: Sequence[float] | None,
    target_control: Sequence[float] | None,
    infer: bool = True,
) -> tuple[Dict[str, Any], Dict[str, Any] | None, str]:
    raw = _correlation(candidate, target, infer=infer)
    adjusted = None
    metric = "raw_pearson"
    if candidate_control is not None and target_control is not None:
        candidate_residual = _residuals(candidate, candidate_control)
        target_residual = _residuals(target, target_control)
        if candidate_residual is not None and target_residual is not None:
            adjusted = _correlation(
                candidate_residual, target_residual, infer=infer
            )
            if adjusted.get("pearson_r") is not None:
                metric = "benchmark_residual_pearson"
    return raw, adjusted, metric


def _holm_adjust(
    records: Sequence[Dict[str, Any]], *, planned_family_size: int
) -> int:
    indexed: list[tuple[int, float]] = []
    for index, record in enumerate(records):
        value = record.get("primary_p_value")
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            indexed.append((index, float(value)))
    indexed.sort(key=lambda item: item[1])
    running = 0.0
    for rank, (index, p_value) in enumerate(indexed):
        adjusted = min(1.0, (planned_family_size - rank) * p_value)
        running = max(running, adjusted)
        records[index]["adjusted_p_value"] = float(f"{running:.12g}")
        records[index]["multiple_testing_family_size"] = planned_family_size
    for record in records:
        record.setdefault("adjusted_p_value", None)
        record.setdefault("multiple_testing_family_size", planned_family_size)
        record["multiple_testing_method"] = MULTIPLE_TESTING_METHOD
    return planned_family_size


def _same_nonzero_sign(first: float | None, second: float | None) -> bool:
    if first is None or second is None or first == 0 or second == 0:
        return False
    return (first > 0) == (second > 0)


def _stability(
    candidate: Sequence[float],
    target: Sequence[float],
    *,
    candidate_control: Sequence[float] | None,
    target_control: Sequence[float] | None,
    required_metric: str,
) -> Dict[str, Any]:
    xa, ya = _finite_pairs(candidate, target)
    midpoint = len(xa) // 2
    candidate_control_array = (
        np.asarray(candidate_control, dtype=float) if candidate_control is not None else None
    )
    target_control_array = (
        np.asarray(target_control, dtype=float) if target_control is not None else None
    )

    def _half(start: int, stop: int | None) -> Dict[str, Any]:
        raw, adjusted, metric = _primary_association(
            xa[start:stop],
            ya[start:stop],
            candidate_control=(
                candidate_control_array[start:stop]
                if candidate_control_array is not None
                else None
            ),
            target_control=(
                target_control_array[start:stop] if target_control_array is not None else None
            ),
            infer=False,
        )
        if required_metric == "benchmark_residual_pearson":
            if adjusted is None or adjusted.get("pearson_r") is None:
                return {
                    "n": raw.get("n", 0),
                    "pearson_r": None,
                    "metric": required_metric,
                    "metric_available": False,
                }
            primary = adjusted
        else:
            primary = raw
        return {
            **primary,
            "metric": metric,
            "metric_available": (
                metric == required_metric and primary.get("pearson_r") is not None
            ),
        }

    first = _half(0, midpoint)
    second = _half(midpoint, None)
    metric_consistent = bool(first.get("metric_available")) and bool(
        second.get("metric_available")
    )
    stable = metric_consistent and _same_nonzero_sign(
        first.get("pearson_r"), second.get("pearson_r")
    )
    return {
        "method": "chronological_half_primary_metric_sign_check_not_out_of_sample",
        "required_metric": required_metric,
        "first_half_n": first["n"],
        "first_half_r": first["pearson_r"],
        "first_half_metric": first.get("metric"),
        "first_half_metric_available": bool(first.get("metric_available")),
        "second_half_n": second["n"],
        "second_half_r": second["pearson_r"],
        "second_half_metric": second.get("metric"),
        "second_half_metric_available": bool(second.get("metric_available")),
        "metric_consistent": metric_consistent,
        "same_nonzero_sign": stable,
    }


def _sampled_returns(prices: pd.DataFrame, horizon: int) -> pd.DataFrame:
    # Fixed anchor: first common observation.  Sampling every Hth endpoint makes
    # adjacent return windows non-overlapping.  H counts common daily
    # observations, not an exchange-calendar guarantee.
    returns = prices.pct_change(periods=horizon, fill_method=None)
    sampled = returns.iloc[horizon::horizon].dropna(how="any")
    return sampled.replace([np.inf, -np.inf], np.nan).dropna(how="any")


def _association_record(
    *,
    target_symbol: str,
    candidate_symbol: str,
    horizon: int,
    regime: str,
    dates: pd.Index,
    candidate: Sequence[float],
    target: Sequence[float],
    candidate_control: Sequence[float] | None,
    target_control: Sequence[float] | None,
    min_samples: int,
    regime_sequence_contiguous: bool,
    regime_episode_count: int,
    family_policy: Mapping[str, Any],
) -> Dict[str, Any]:
    paired_candidate, _ = _finite_pairs(candidate, target)
    preliminary_sample_size = int(len(paired_candidate))
    inference_eligible, withheld_reasons = _inference_decision(
        sample_size=preliminary_sample_size,
        min_samples=min_samples,
        regime_sequence_contiguous=regime_sequence_contiguous,
        family_policy=family_policy,
    )
    raw, adjusted, metric = _primary_association(
        candidate,
        target,
        candidate_control=candidate_control,
        target_control=target_control,
        infer=inference_eligible,
    )
    primary = adjusted if adjusted and adjusted.get("pearson_r") is not None else raw
    sample_size = int(primary["n"])
    return {
        "target_symbol": target_symbol,
        "related_symbol": candidate_symbol,
        "horizon_common_observations": horizon,
        "window_sampling": "non_overlapping_fixed_first_common_observation_anchor",
        "regime": regime,
        "sample_size": sample_size,
        "minimum_sample_size": min_samples,
        "sample_eligible": sample_size >= min_samples,
        "regime_sequence_contiguous": regime_sequence_contiguous,
        "regime_episode_count": regime_episode_count,
        "inference_eligible": inference_eligible,
        "inference_withheld_reasons": withheld_reasons,
        "first_window_end": dates[0].isoformat() if len(dates) else None,
        "last_window_end": dates[-1].isoformat() if len(dates) else None,
        "raw_association": raw,
        "benchmark_adjusted_association": adjusted,
        "primary_metric": metric,
        "primary_r": primary.get("pearson_r"),
        "primary_p_value": primary.get("p_value"),
        "target_beta_to_related": _beta(target, candidate),
        "interpretation_class": "contemporaneous_association_only",
        "causal_status": "not_established",
    }


def _lead_lag_record(
    *,
    target_symbol: str,
    candidate_symbol: str,
    horizon: int,
    lag: int,
    regime: str,
    dates: pd.Index,
    candidate: Sequence[float],
    future_target: Sequence[float],
    candidate_control: Sequence[float] | None,
    target_control: Sequence[float] | None,
    min_samples: int,
    regime_sequence_contiguous: bool,
    regime_episode_count: int,
    family_policy: Mapping[str, Any],
) -> Dict[str, Any]:
    paired_candidate, _ = _finite_pairs(candidate, future_target)
    preliminary_sample_size = int(len(paired_candidate))
    inference_eligible, withheld_reasons = _inference_decision(
        sample_size=preliminary_sample_size,
        min_samples=min_samples,
        regime_sequence_contiguous=regime_sequence_contiguous,
        family_policy=family_policy,
    )
    raw, adjusted, metric = _primary_association(
        candidate,
        future_target,
        candidate_control=candidate_control,
        target_control=target_control,
        infer=inference_eligible,
    )
    primary = adjusted if adjusted and adjusted.get("pearson_r") is not None else raw
    sample_size = int(primary["n"])
    stability = _stability(
        candidate,
        future_target,
        candidate_control=candidate_control,
        target_control=target_control,
        required_metric=metric,
    )
    return {
        "target_symbol": target_symbol,
        "candidate_leader": candidate_symbol,
        "horizon_common_observations": horizon,
        "lag_windows": lag,
        "lead_common_observations": horizon * lag,
        "window_sampling": "non_overlapping_fixed_first_common_observation_anchor",
        "regime_at_candidate_close": regime,
        "sample_size": sample_size,
        "minimum_sample_size": min_samples,
        "sample_eligible": sample_size >= min_samples,
        "regime_sequence_contiguous": regime_sequence_contiguous,
        "regime_episode_count": regime_episode_count,
        "inference_eligible": inference_eligible,
        "inference_withheld_reasons": withheld_reasons,
        "first_candidate_window_end": dates[0].isoformat() if len(dates) else None,
        "last_candidate_window_end": dates[-1].isoformat() if len(dates) else None,
        "raw_association": raw,
        "benchmark_adjusted_association": adjusted,
        "primary_metric": metric,
        "primary_r": primary.get("pearson_r"),
        "primary_p_value": primary.get("p_value"),
        "temporal_sign_stability": stability,
        "interpretation_class": "exploratory_lead_lag_hypothesis_only",
        "predictive_validation_status": "not_established",
        "causal_status": "not_established",
    }


def _finalize_status(records: Sequence[Dict[str, Any]], *, alpha: float, lead_lag: bool) -> None:
    for record in records:
        if not record.get("sample_eligible"):
            status = "insufficient_sample"
        elif not record.get("inference_eligible"):
            status = "inference_withheld"
        elif record.get("adjusted_p_value") is None or record["adjusted_p_value"] > alpha:
            status = (
                "inference_unavailable"
                if record.get("adjusted_p_value") is None
                else "not_detected_after_multiple_testing"
            )
        elif lead_lag and not (record.get("temporal_sign_stability") or {}).get(
            "same_nonzero_sign"
        ):
            status = "unstable_across_chronological_halves"
        elif lead_lag:
            status = "exploratory_association_not_predictive_or_causal"
        else:
            status = "statistically_detectable_association_not_causal"
        record["screen_status"] = status


def _load_structural_snapshot(
    descriptor: Mapping[str, Any] | None,
    *,
    allowed_root: Path,
    as_of: datetime,
    scope: set[str],
    maximum_bytes: int,
) -> Dict[str, Any]:
    if descriptor is None:
        return {
            "status": "not_provided",
            "bytes": 0,
            "relationships": [],
            "note": "Price association cannot substitute for holdings, index, supply-chain, or revenue exposure data.",
        }
    path, payload, observed_sha = _bounded_verified_bytes(
        descriptor,
        allowed_root=allowed_root,
        label="structural exposure snapshot",
        maximum_bytes=maximum_bytes,
    )
    source = _strict_json_object(payload, label="structural exposure snapshot")
    if source.get("schema_version") != "structural_exposure_snapshot_v1":
        raise ValueError("unsupported structural exposure snapshot schema")
    observed_at = _parse_timestamp(source.get("observed_at"), label="structural observed_at")
    if observed_at > as_of:
        raise ValueError("structural exposure snapshot was observed after as_of")
    raw_relationships = source.get("relationships")
    if not isinstance(raw_relationships, list):
        raise ValueError("structural exposure relationships must be a list")

    relationships: list[Dict[str, Any]] = []
    for position, raw in enumerate(raw_relationships):
        if not isinstance(raw, Mapping):
            raise ValueError(f"structural relationship {position} must be an object")
        source_symbol = _symbol(raw.get("source_symbol"))
        target_symbol = _symbol(raw.get("target_symbol"))
        relation_type = str(raw.get("relationship_type") or "").strip()
        if relation_type not in _STRUCTURAL_TYPES:
            raise ValueError(f"structural relationship {position} has an unsupported type")
        effective_at = _parse_timestamp(
            raw.get("effective_at"), label=f"structural relationship {position} effective_at"
        )
        if effective_at > as_of:
            raise ValueError(f"structural relationship {position} is effective after as_of")
        provenance = raw.get("source")
        if not isinstance(provenance, Mapping):
            raise ValueError(f"structural relationship {position} requires source provenance")
        publisher = str(provenance.get("publisher") or "").strip()
        document_id = str(provenance.get("document_id") or "").strip()
        published_at = _parse_timestamp(
            provenance.get("published_at"),
            label=f"structural relationship {position} source published_at",
        )
        if not publisher or not document_id:
            raise ValueError(f"structural relationship {position} source is incomplete")
        if published_at > as_of:
            raise ValueError(f"structural relationship {position} source was published after as_of")
        if published_at > observed_at:
            raise ValueError(
                f"structural relationship {position} source was published after the snapshot observation"
            )
        if source_symbol not in scope and target_symbol not in scope:
            continue
        numeric_value = raw.get("value")
        if numeric_value is not None:
            try:
                numeric_value = float(numeric_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"structural relationship {position} value is not numeric") from exc
            if not math.isfinite(numeric_value):
                raise ValueError(f"structural relationship {position} value is not finite")
        relationships.append(
            {
                "source_symbol": source_symbol,
                "target_symbol": target_symbol,
                "relationship_type": relation_type,
                "value": numeric_value,
                "unit": str(raw.get("unit") or "").strip() or None,
                "effective_at": effective_at.isoformat(),
                "provenance": {
                    "publisher": publisher,
                    "document_id": document_id,
                    "published_at": published_at.isoformat(),
                },
                "assertion_class": "source_declared_structural_exposure",
                "price_impact_direction": "not_inferred",
                "causal_status": "not_established",
            }
        )
    return {
        "status": "source_bound",
        "snapshot_path": str(path),
        "snapshot_sha256": observed_sha,
        "bytes": len(payload),
        "observed_at": observed_at.isoformat(),
        "relationships": relationships,
        "note": "A sourced structural link does not establish the sign, timing, or size of a price effect.",
    }


def _runtime_implementation_binding() -> Dict[str, Any]:
    policy_path = Path(str(market_session_policy.__file__)).resolve()
    timezone_key = str(getattr(market_session_policy.ET, "key", "America/New_York"))
    timezone_file: Path | None = None
    for raw_root in zoneinfo.TZPATH:
        candidate = Path(raw_root) / Path(*timezone_key.split("/"))
        if candidate.is_file():
            timezone_file = candidate.resolve()
            break
    try:
        tzdata_version = importlib.metadata.version("tzdata")
    except importlib.metadata.PackageNotFoundError:
        tzdata_version = "system_zoneinfo"
    timezone_binding: Dict[str, Any] = {
        "key": timezone_key,
        "tzdata_version": tzdata_version,
        "search_path": [str(value) for value in zoneinfo.TZPATH],
        "resolved_file": str(timezone_file) if timezone_file else None,
        "resolved_file_sha256": (
            hashlib.sha256(timezone_file.read_bytes()).hexdigest()
            if timezone_file is not None
            else None
        ),
    }
    return {
        "module_path": str(Path(__file__).resolve()),
        "module_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "market_session_module_path": str(policy_path),
        "market_session_module_sha256": hashlib.sha256(policy_path.read_bytes()).hexdigest(),
        "python_version": sys.version,
        "python_implementation": platform.python_implementation(),
        "platform_system": platform.system(),
        "platform_machine": platform.machine(),
        "numpy_version": np.__version__,
        "numpy_bit_generator": type(np.random.default_rng().bit_generator).__name__,
        "pandas_version": pd.__version__,
        "timezone": timezone_binding,
    }


def build_relationship_evidence(
    *,
    target_symbol: str,
    candidate_symbols: Sequence[str],
    price_snapshots: Mapping[str, Mapping[str, Any]],
    allowed_input_root: Path | str,
    as_of: datetime | str,
    benchmark_symbol: str | None = None,
    regime_symbol: str | None = None,
    structural_snapshot: Mapping[str, Any] | None = None,
    horizons: Sequence[int] = DEFAULT_HORIZONS,
    lags: Sequence[int] = DEFAULT_LAGS,
    regimes: Sequence[str] = DEFAULT_REGIMES,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    alpha: float = DEFAULT_ALPHA,
    maximum_input_bytes: int = MAX_INPUT_BYTES,
) -> Dict[str, Any]:
    """Build deterministic observational evidence from pre-saved snapshots.

    ``price_snapshots`` maps symbols to
    ``{"path": ..., "sha256": ..., "observed_at": ...}``.  The expected
    digest and timezone-aware observation time are mandatory.  The function
    never discovers, refreshes, downloads, or overwrites data.
    """
    cutoff = _parse_as_of(as_of)
    root = Path(allowed_input_root).resolve()
    target = _symbol(target_symbol)
    candidates = [_symbol(item) for item in candidate_symbols]
    if not candidates or len(set(candidates)) != len(candidates):
        raise ValueError("candidate_symbols must be a non-empty unique sequence")
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError(f"candidate_symbols may contain at most {MAX_CANDIDATES} symbols")
    if target in candidates:
        raise ValueError("target_symbol cannot also be a candidate")
    benchmark = _symbol(benchmark_symbol) if benchmark_symbol else None
    regime_reference = _symbol(regime_symbol) if regime_symbol else (benchmark or target)
    if benchmark == target:
        raise ValueError("benchmark_symbol must be distinct from target_symbol")
    if benchmark and benchmark in candidates:
        raise ValueError("benchmark_symbol must be separate from candidate_symbols")

    if any(isinstance(value, bool) or not isinstance(value, int) for value in horizons):
        raise ValueError("horizons must contain integers without coercion")
    if any(isinstance(value, bool) or not isinstance(value, int) for value in lags):
        raise ValueError("lags must contain integers without coercion")
    normalized_horizons = tuple(horizons)
    normalized_lags = tuple(lags)
    normalized_regimes = tuple(str(value).strip() for value in regimes)
    if (
        not normalized_horizons
        or len(set(normalized_horizons)) != len(normalized_horizons)
        or any(value <= 0 or value > 252 for value in normalized_horizons)
    ):
        raise ValueError("horizons must contain unique integers from 1 through 252")
    if (
        not normalized_lags
        or len(set(normalized_lags)) != len(normalized_lags)
        or any(value <= 0 or value > 20 for value in normalized_lags)
    ):
        raise ValueError("lags must contain unique integers from 1 through 20")
    if (
        not normalized_regimes
        or len(set(normalized_regimes)) != len(normalized_regimes)
        or any(value not in DEFAULT_REGIMES for value in normalized_regimes)
    ):
        raise ValueError(f"regimes must be drawn from {DEFAULT_REGIMES}")
    if isinstance(min_samples, bool) or not isinstance(min_samples, int):
        raise ValueError("min_samples must be an integer without coercion")
    if min_samples < 10:
        raise ValueError("min_samples must be at least 10")
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0 < alpha < 1:
        raise ValueError("alpha must be between zero and one")
    if (
        isinstance(maximum_input_bytes, bool)
        or not isinstance(maximum_input_bytes, int)
        or maximum_input_bytes <= 0
        or maximum_input_bytes > MAX_INPUT_BYTES
    ):
        raise ValueError(
            f"maximum_input_bytes must be an integer from 1 through {MAX_INPUT_BYTES}"
        )

    planned_contemporaneous = (
        len(candidates) * len(normalized_horizons) * len(normalized_regimes)
    )
    planned_lead_lag = planned_contemporaneous * len(normalized_lags)
    planned_total = planned_contemporaneous + planned_lead_lag
    if planned_total > MAX_HYPOTHESIS_RECORDS:
        raise ValueError(
            "hypothesis plan exceeds the bounded analysis budget: "
            f"{planned_total} > {MAX_HYPOTHESIS_RECORDS}"
        )
    contemporaneous_policy = _family_inference_policy(
        planned_contemporaneous, alpha=float(alpha)
    )
    lead_lag_policy = _family_inference_policy(planned_lead_lag, alpha=float(alpha))

    required_symbols = {target, *candidates, regime_reference}
    if benchmark:
        required_symbols.add(benchmark)
    normalized_descriptors: Dict[str, Mapping[str, Any]] = {}
    for key, value in price_snapshots.items():
        normalized_key = _symbol(key)
        if normalized_key in normalized_descriptors:
            raise ValueError("price snapshot descriptor symbols must be unique")
        normalized_descriptors[normalized_key] = value
    missing = sorted(required_symbols - set(normalized_descriptors))
    if missing:
        raise ValueError(f"missing price snapshot descriptors: {', '.join(missing)}")

    # Preflight every byte-bearing input before parsing any CSV or JSON.  The
    # same checks run again during the bounded reads to catch path/size changes.
    preflight_total_bytes = 0
    for symbol in sorted(required_symbols):
        descriptor = normalized_descriptors[symbol]
        _, snapshot_size = _preflight_bounded_file(
            descriptor,
            allowed_root=root,
            label=f"{symbol} price snapshot",
            maximum_bytes=maximum_input_bytes,
        )
        _, manifest_size = _preflight_bounded_file(
            {
                "path": descriptor.get("manifest_path"),
                "sha256": descriptor.get("manifest_sha256"),
            },
            allowed_root=root,
            label=f"{symbol} price provenance manifest",
            maximum_bytes=maximum_input_bytes,
        )
        preflight_total_bytes += snapshot_size + manifest_size
    if structural_snapshot is not None:
        _, structural_size = _preflight_bounded_file(
            structural_snapshot,
            allowed_root=root,
            label="structural exposure snapshot",
            maximum_bytes=maximum_input_bytes,
        )
        preflight_total_bytes += structural_size
    if preflight_total_bytes > MAX_TOTAL_INPUT_BYTES:
        raise ValueError("relationship inputs exceed the aggregate size budget")

    closes: Dict[str, pd.Series] = {}
    bindings: list[Dict[str, Any]] = []
    for symbol in sorted(required_symbols):
        close, binding = _load_price_snapshot(
            symbol,
            normalized_descriptors[symbol],
            allowed_root=root,
            as_of=cutoff,
            maximum_bytes=maximum_input_bytes,
        )
        closes[symbol] = close
        bindings.append(binding)
    snapshot_hashes = [str(binding["sha256"]) for binding in bindings]
    if len(set(snapshot_hashes)) != len(snapshot_hashes):
        raise ValueError("distinct symbols cannot share one price snapshot binding")
    structural = _load_structural_snapshot(
        structural_snapshot,
        allowed_root=root,
        as_of=cutoff,
        scope=required_symbols,
        maximum_bytes=maximum_input_bytes,
    )
    total_input_bytes = sum(
        int(binding.get("bytes") or 0) + int(binding.get("manifest_bytes") or 0)
        for binding in bindings
    ) + int(structural.get("bytes") or 0)
    if total_input_bytes > MAX_TOTAL_INPUT_BYTES:
        raise ValueError("relationship inputs exceed the aggregate size budget")

    regime_features = _causal_regime_features(closes[regime_reference])
    contemporaneous: list[Dict[str, Any]] = []
    lead_lag: list[Dict[str, Any]] = []
    pair_coverage: list[Dict[str, Any]] = []

    for candidate in candidates:
        columns = [closes[target].rename("target"), closes[candidate].rename("candidate")]
        if benchmark:
            columns.append(closes[benchmark].rename("benchmark"))
        common_prices = pd.concat(columns, axis=1, join="inner").dropna(how="any")
        pair_coverage.append(
            {
                "target_symbol": target,
                "related_symbol": candidate,
                "common_daily_closes": int(len(common_prices)),
                "first_common_session": (
                    common_prices.index[0].isoformat() if len(common_prices) else None
                ),
                "last_common_session": (
                    common_prices.index[-1].isoformat() if len(common_prices) else None
                ),
            }
        )
        for horizon in normalized_horizons:
            block = _sampled_returns(common_prices, horizon)
            features = regime_features.reindex(block.index)
            for regime in normalized_regimes:
                mask = _regime_mask(features, regime).fillna(False).to_numpy(dtype=bool)
                positions = np.flatnonzero(mask)
                sequence_contiguous, episode_count = _regime_sequence_shape(positions)
                selected = block.iloc[positions]
                candidate_control = (
                    selected["benchmark"].to_numpy(dtype=float) if benchmark else None
                )
                target_control = candidate_control
                contemporaneous.append(
                    _association_record(
                        target_symbol=target,
                        candidate_symbol=candidate,
                        horizon=horizon,
                        regime=regime,
                        dates=selected.index,
                        candidate=selected["candidate"].to_numpy(dtype=float),
                        target=selected["target"].to_numpy(dtype=float),
                        candidate_control=candidate_control,
                        target_control=target_control,
                        min_samples=min_samples,
                        regime_sequence_contiguous=sequence_contiguous,
                        regime_episode_count=episode_count,
                        family_policy=contemporaneous_policy,
                    )
                )

            for lag in normalized_lags:
                if len(block) <= lag:
                    predictor = block.iloc[0:0]
                    outcome = block.iloc[0:0]
                else:
                    predictor = block.iloc[:-lag]
                    outcome = block.iloc[lag:]
                predictor_features = features.iloc[: len(predictor)]
                for regime in normalized_regimes:
                    mask = _regime_mask(predictor_features, regime).fillna(False).to_numpy(
                        dtype=bool
                    )
                    positions = np.flatnonzero(mask)
                    sequence_contiguous, episode_count = _regime_sequence_shape(positions)
                    selected_predictor = predictor.iloc[positions]
                    selected_outcome = outcome.iloc[positions]
                    candidate_control = (
                        selected_predictor["benchmark"].to_numpy(dtype=float)
                        if benchmark
                        else None
                    )
                    target_control = (
                        selected_outcome["benchmark"].to_numpy(dtype=float)
                        if benchmark
                        else None
                    )
                    lead_lag.append(
                        _lead_lag_record(
                            target_symbol=target,
                            candidate_symbol=candidate,
                            horizon=horizon,
                            lag=lag,
                            regime=regime,
                            dates=selected_predictor.index,
                            candidate=selected_predictor["candidate"].to_numpy(dtype=float),
                            future_target=selected_outcome["target"].to_numpy(dtype=float),
                            candidate_control=candidate_control,
                            target_control=target_control,
                            min_samples=min_samples,
                            regime_sequence_contiguous=sequence_contiguous,
                            regime_episode_count=episode_count,
                            family_policy=lead_lag_policy,
                        )
                    )

    contemporaneous_family = _holm_adjust(
        contemporaneous, planned_family_size=planned_contemporaneous
    )
    lead_lag_family = _holm_adjust(
        lead_lag, planned_family_size=planned_lead_lag
    )
    _finalize_status(contemporaneous, alpha=alpha, lead_lag=False)
    _finalize_status(lead_lag, alpha=alpha, lead_lag=True)

    packet: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "method_version": METHOD_VERSION,
        "evidence_as_of": cutoff.isoformat(),
        "research_only": True,
        "target_symbol": target,
        "candidate_symbols": candidates,
        "benchmark_symbol": benchmark,
        "regime_symbol": regime_reference,
        "input_bindings": bindings,
        "input_budget": {
            "candidate_count": len(candidates),
            "maximum_input_bytes_per_file": maximum_input_bytes,
            "total_bound_bytes": total_input_bytes,
            "preflight_total_bytes": preflight_total_bytes,
            "maximum_total_input_bytes": MAX_TOTAL_INPUT_BYTES,
            "maximum_candidates": MAX_CANDIDATES,
            "maximum_daily_rows_per_symbol": MAX_DAILY_ROWS,
            "planned_hypothesis_records": planned_total,
            "maximum_hypothesis_records": MAX_HYPOTHESIS_RECORDS,
        },
        "pair_coverage": pair_coverage,
        "structural_exposures": structural,
        "contemporaneous_associations": contemporaneous,
        "lead_lag_hypotheses": lead_lag,
        "methodology": {
            "return_windows": "non-overlapping close-to-close returns on common daily observations",
            "horizons_common_observations": list(normalized_horizons),
            "lead_lag_windows": list(normalized_lags),
            "minimum_samples_per_slice": min_samples,
            "regimes": list(normalized_regimes),
            "regime_policy_version": REGIME_POLICY_VERSION,
            "regime_policy": (
                "Trend uses close/EMA20/EMA50 available at each close; high volatility compares "
                "rolling 20-session volatility with its prior expanding median."
            ),
            "benchmark_adjustment": (
                "Both series are separately residualized on their same-window benchmark return; "
                "this is association control, not causal identification."
                if benchmark
                else "not_requested"
            ),
            "multiple_testing": {
                "method": MULTIPLE_TESTING_METHOD,
                "alpha": alpha,
                "contemporaneous_family_size": contemporaneous_family,
                "lead_lag_family_size": lead_lag_family,
                "contemporaneous_inference_policy": contemporaneous_policy,
                "lead_lag_inference_policy": lead_lag_policy,
            },
            "dependence_aware_inference": {
                "method": "moving-block bootstrap interval plus block-permutation null",
                "resamples": DEPENDENCE_RESAMPLES,
                "block_length_policy": "round(n^(1/3)), bounded to [2, n/3]",
                "maximum_observations_per_inferential_slice": MAX_INFERENCE_OBSERVATIONS,
                "regime_policy": (
                    "Inference is withheld when selected observations span more than one "
                    "discontinuous regime episode; descriptive association remains available."
                ),
                "scope": "exploratory dependence-aware screen; not a causal or predictive validation",
            },
        },
        "implementation_binding": _runtime_implementation_binding(),
        "causality_assessment": {
            "status": "not_established",
            "one_stock_causes_another": False,
            "reason": (
                "Observational close-to-close association and temporal ordering cannot identify a "
                "causal price effect. Common factors, constituent overlap, closing-time mismatch, "
                "selection, autocorrelation, and unobserved events remain plausible explanations."
            ),
            "required_for_stronger_claims": [
                "preregistered event definitions and timestamps available at decision time",
                "credible identification design with explicit confounder controls",
                "null events and negative controls",
                "independent holdout replication across regimes and horizons",
                "economic-magnitude and cost-aware validation, not p-values alone",
            ],
        },
        "limitations": [
            "Daily closes cannot establish intraday information flow or order-flow causality.",
            "Horizons count common daily observations; missing or asynchronous dates can make elapsed calendar time longer.",
            "Non-overlapping windows reduce label overlap but do not make market returns independent.",
            "Moving-block resampling models local dependence only; nonstationarity and regime clustering can still invalidate inference.",
            "Inferential output is withheld when multiplicity exceeds permutation resolution or bounded compute limits.",
            "Discontinuous regime slices remain descriptive until an episode-aware dependence method is implemented.",
            "Holm-Bonferroni controls the reported dependence-aware screening families; unreported exploration would enlarge the true family.",
            "Chronological-half sign checks are stability diagnostics, not independent out-of-sample validation.",
            "Regime slices can be underpowered and are explicitly sample-gated.",
            "The completed-session rule models normal US closes; exchange holidays and early closes need a dedicated calendar.",
            "Corporate actions, ETF rebalances, survivorship, and asynchronous international closes require separate evidence.",
            "The completed-session policy is for US daily equities/ETFs/indexes; futures, FX, crypto, and non-US listings require their own calendars.",
            "Input observation timestamps are caller-supplied assertions; independent custody or a signed manifest is required for external attestation.",
            "This packet is research evidence only and grants no live, paper, evaluation, or order authority.",
        ],
    }
    packet["packet_sha256"] = _canonical_sha256(packet)
    return packet


__all__ = [
    "DEFAULT_ALPHA",
    "DEFAULT_HORIZONS",
    "DEFAULT_LAGS",
    "DEFAULT_MIN_SAMPLES",
    "DEFAULT_REGIMES",
    "METHOD_VERSION",
    "MULTIPLE_TESTING_METHOD",
    "REGIME_POLICY_VERSION",
    "SCHEMA_VERSION",
    "build_relationship_evidence",
]
