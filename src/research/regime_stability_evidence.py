"""Exact-strategy regime and stability diagnostics from sealed backtest inputs.

This module deliberately separates *reproducible historical diagnostics* from
promotion evidence.  It reloads a bounded strategy artifact and checksum-bound
OHLCV snapshot, verifies the artifact's complete implementation manifest,
replays the exact saved strategy, and only then computes costed-R results by a
point-in-time regime policy and fixed sequential windows.

The current policy was not preregistered before the saved historical QQQ sample
was observed.  Results therefore carry ``gate_eligible = False``.  They are
useful for finding weak regimes and for freezing the next experiment, but must
not be presented as independent holdout, shadow, paper, or promotion evidence.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Mapping, Sequence

import numpy as np
import pandas as pd

from src.backtest.evidence_validation import validate_pattern_evidence
from src.backtest.execution import data_fingerprint, validate_ohlcv
from src.backtest.pattern_backtester import (
    PatternBacktestConfig,
    PatternBacktestEngine,
    PatternBacktestResult,
)
from src.data.datafill.refresh_pattern_backtests import (
    STRATEGY_IMPLEMENTATION_PATHS,
)
from src.research.bounded_io import read_bounded_regular_file
from src.research.reliability_evidence import canonical_sha256, strategy_identity


SCHEMA_VERSION = "exact_strategy_regime_stability_v1"
REGIME_POLICY_VERSION = "point_in_time_trend_atr_v1"
STABILITY_POLICY_VERSION = "expanding_fixed_policy_126_bar_v1"
TREND_REGIMES = ("bull", "bear", "sideways")
REQUIRED_REGIMES = (*TREND_REGIMES, "high_volatility")
HIGH_VOLATILITY_ATR_PCT = 2.5
STABILITY_TRAINING_BARS = 252
STABILITY_TEST_BARS = 126
STABILITY_MIN_TRAIN_TRADES = 15
STABILITY_MIN_TEST_TRADES = 5
_SHA256_LENGTH = 64
_EXECUTED_STRATEGY_MODULES = {
    "src/backtest/evidence_validation.py": "src.backtest.evidence_validation",
    "src/backtest/execution.py": "src.backtest.execution",
    "src/backtest/pattern_backtester.py": "src.backtest.pattern_backtester",
    "src/backtest/rr_sanity.py": "src.backtest.rr_sanity",
    "src/data/datafill/refresh_pattern_backtests.py": (
        "src.data.datafill.refresh_pattern_backtests"
    ),
    "src/processors/indicators.py": "src.processors.indicators",
    "src/processors/patterns.py": "src.processors.patterns",
}


def _capture_executed_strategy_sources() -> tuple[dict[str, Path], dict[str, str]]:
    paths: dict[str, Path] = {}
    hashes: dict[str, str] = {}
    for relative, module_name in _EXECUTED_STRATEGY_MODULES.items():
        module = sys.modules.get(module_name)
        raw_path = getattr(module, "__file__", None)
        if not isinstance(raw_path, str) or not raw_path:
            continue
        source_path = Path(raw_path).resolve()
        try:
            payload = source_path.read_bytes()
        except OSError:
            continue
        paths[relative] = source_path
        hashes[relative] = hashlib.sha256(payload).hexdigest()
    return paths, hashes


_LOADED_STRATEGY_PATHS, _LOADED_STRATEGY_SHA256 = (
    _capture_executed_strategy_sources()
)


def _parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError("as_of must be an explicit valid date or datetime")
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("as_of must be an explicit valid date or datetime") from exc


def _unique_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _strict_json_loads(payload: bytes | str) -> Any:
    value = json.loads(
        payload,
        parse_constant=lambda constant: (_ for _ in ()).throw(
            ValueError(f"invalid JSON constant: {constant}")
        ),
        object_pairs_hook=_unique_json_pairs,
    )
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("non-finite JSON number")
        if isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return value


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _valid_sha256(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return len(text) == _SHA256_LENGTH and all(char in "0123456789abcdef" for char in text)


def _load_verified_inputs(
    strategy_backtest_path: Path | str,
    *,
    allowed_snapshot_root: Path | str,
    strategy_source_root: Path | str,
    as_of: Any,
    max_artifact_bytes: int,
    max_snapshot_bytes: int,
    snapshot_path_override: Path | str | None = None,
) -> tuple[Dict[str, Any], pd.DataFrame, Dict[str, Any]]:
    """Load exact bytes and verify artifact, snapshot, data, and source bindings."""
    source_root = Path(strategy_source_root).resolve()
    artifact_path = Path(os.path.abspath(Path(strategy_backtest_path).expanduser()))
    artifact_bytes = read_bounded_regular_file(
        artifact_path,
        root=artifact_path.parent,
        maximum_bytes=max_artifact_bytes,
        label="strategy artifact",
    )
    try:
        source = _strict_json_loads(artifact_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("strategy artifact is not valid JSON") from exc
    if not isinstance(source, dict):
        raise ValueError("strategy artifact must contain a JSON object")

    snapshot = source.get("input_snapshot")
    if not isinstance(snapshot, Mapping):
        raise ValueError("strategy artifact has no sealed input snapshot")
    snapshot_root = Path(allowed_snapshot_root).resolve()
    snapshot_path = (
        Path(os.path.abspath(Path(snapshot_path_override).expanduser()))
        if snapshot_path_override is not None
        else Path(
            os.path.abspath(Path(str(snapshot.get("path") or "")).expanduser())
        )
    )
    if not snapshot_path.is_relative_to(snapshot_root):
        raise ValueError("snapshot is outside the allowed input directory")
    snapshot_bytes = read_bounded_regular_file(
        snapshot_path,
        root=snapshot_root,
        maximum_bytes=max_snapshot_bytes,
        label="snapshot",
    )
    observed_snapshot_sha = _sha256_bytes(snapshot_bytes)
    expected_snapshot_sha = str(snapshot.get("sha256") or "").strip().lower()
    if not _valid_sha256(expected_snapshot_sha) or observed_snapshot_sha != expected_snapshot_sha:
        raise ValueError("sealed snapshot checksum mismatch")

    try:
        frame = pd.read_csv(
            io.BytesIO(snapshot_bytes), index_col=0, float_precision="round_trip"
        )
    except (UnicodeDecodeError, pd.errors.ParserError) as exc:
        raise ValueError("sealed snapshot is not valid OHLCV CSV") from exc
    frame.index = pd.to_datetime(frame.index, utc=True)
    frame = validate_ohlcv(frame)
    if not frame.index.is_monotonic_increasing or not frame.index.is_unique:
        raise ValueError("sealed snapshot index must be strictly unique and chronological")
    if frame.index[-1].date() > _parse_date(as_of):
        raise ValueError("sealed snapshot contains data after trusted as_of")

    validation = source.get("validation")
    if not isinstance(validation, Mapping):
        raise ValueError("strategy artifact has no validation contract")
    expected_data_hash = str(validation.get("data_hash") or "").strip().lower()
    observed_data_hash = data_fingerprint(frame)
    if not _valid_sha256(expected_data_hash) or observed_data_hash != expected_data_hash:
        raise ValueError("normalized snapshot fingerprint mismatch")

    strategy_version, strategy_manifest_sha, strategy_manifest = strategy_identity(source)
    if not strategy_version or strategy_manifest.get("implementation_hashes_complete") is not True:
        raise ValueError("canonical strategy identity is incomplete")
    implementation_hashes = strategy_manifest.get("implementation_hashes")
    if not isinstance(implementation_hashes, Mapping):
        raise ValueError("strategy implementation manifest is missing")
    required_paths = set(STRATEGY_IMPLEMENTATION_PATHS)
    if set(implementation_hashes) != required_paths:
        raise ValueError("strategy implementation dependency set is incomplete or unexpected")

    observed_implementation_hashes: Dict[str, str] = {}
    for relative in STRATEGY_IMPLEMENTATION_PATHS:
        dependency = source_root / relative
        try:
            dependency_bytes = read_bounded_regular_file(
                dependency,
                root=source_root,
                maximum_bytes=30_000_000,
                label=f"strategy implementation dependency {relative}",
            )
        except ValueError as exc:
            raise ValueError(
                f"strategy implementation dependency is missing or unsafe: {relative}"
            ) from exc
        digest = _sha256_bytes(dependency_bytes)
        observed_implementation_hashes[relative] = digest
        if digest != implementation_hashes.get(relative):
            raise ValueError(f"strategy implementation drift: {relative}")
        if relative in _EXECUTED_STRATEGY_MODULES:
            loaded_path = _LOADED_STRATEGY_PATHS.get(relative)
            loaded_digest = _LOADED_STRATEGY_SHA256.get(relative)
            if loaded_path is None or loaded_digest is None:
                raise ValueError(
                    f"loaded strategy implementation provenance is missing: {relative}"
                )
            try:
                loaded_bytes = read_bounded_regular_file(
                    loaded_path,
                    root=loaded_path.parent,
                    maximum_bytes=30_000_000,
                    label=f"loaded strategy implementation {relative}",
                )
            except ValueError as exc:
                raise ValueError(
                    f"loaded strategy implementation is missing or unsafe: {relative}"
                ) from exc
            current_loaded_digest = _sha256_bytes(loaded_bytes)
            if (
                current_loaded_digest != loaded_digest
                or digest != loaded_digest
            ):
                raise ValueError(
                    f"loaded strategy implementation differs from verified source: {relative}"
                )

    bindings = {
        "artifact_path": (
            artifact_path.relative_to(source_root).as_posix()
            if artifact_path.is_relative_to(source_root)
            else str(artifact_path)
        ),
        "artifact_sha256": _sha256_bytes(artifact_bytes),
        "snapshot_path": (
            snapshot_path.relative_to(source_root).as_posix()
            if snapshot_path.is_relative_to(source_root)
            else str(snapshot_path)
        ),
        "snapshot_sha256": observed_snapshot_sha,
        "source_data_sha256": observed_data_hash,
        "strategy_version": strategy_version,
        "strategy_manifest_sha256": strategy_manifest_sha,
        "strategy_identity_manifest": strategy_manifest,
        "implementation_hashes_verified": observed_implementation_hashes,
        "implementation_manifest_complete": True,
    }
    return source, frame, bindings


def point_in_time_regime_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Return causal trend/ATR features; every row uses that row and prior rows only."""
    checked = validate_ohlcv(frame.copy())
    checked.index = pd.to_datetime(checked.index, utc=True)
    close = checked["Close"].astype(float)
    high = checked["High"].astype(float)
    low = checked["Low"].astype(float)
    previous_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    # ``adjust=False`` is recursive and causal.  ``min_periods`` prevents an
    # incompletely warmed feature from being mistaken for measured evidence.
    ema50 = close.ewm(span=50, adjust=False, min_periods=50).mean()
    ema200 = close.ewm(span=200, adjust=False, min_periods=200).mean()
    atr14 = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    atr_pct = atr14 / close * 100

    trend = pd.Series("unmeasured", index=checked.index, dtype="object")
    warmed = ema50.notna() & ema200.notna()
    trend.loc[warmed & (close >= ema200) & (ema50 > ema200)] = "bull"
    trend.loc[warmed & (close <= ema200) & (ema50 < ema200)] = "bear"
    trend.loc[warmed & ~trend.isin(("bull", "bear"))] = "sideways"
    return pd.DataFrame(
        {
            "close": close,
            "ema50": ema50,
            "ema200": ema200,
            "atr14": atr14,
            "atr_pct": atr_pct,
            "trend_regime": trend,
            "high_volatility": atr_pct >= HIGH_VOLATILITY_ATR_PCT,
        },
        index=checked.index,
    )


def _trade_records(
    trades: Sequence[PatternBacktestResult],
    frame: pd.DataFrame,
) -> tuple[list[Dict[str, Any]], int]:
    features = point_in_time_regime_features(frame)
    position_by_timestamp = {stamp: i for i, stamp in enumerate(features.index)}
    records: list[Dict[str, Any]] = []
    unmeasured = 0
    for trade in trades:
        signal = pd.to_datetime(trade.signal_date, utc=True)
        entry = pd.to_datetime(trade.entry_date, utc=True)
        exit_at = pd.to_datetime(trade.exit_date, utc=True)
        if signal not in position_by_timestamp or entry not in position_by_timestamp or exit_at not in position_by_timestamp:
            raise ValueError("replayed trade timestamp is outside the sealed snapshot")
        signal_index = position_by_timestamp[signal]
        entry_index = position_by_timestamp[entry]
        exit_index = position_by_timestamp[exit_at]
        if not signal_index < entry_index <= exit_index:
            raise ValueError("replayed trade violates signal/entry/exit chronology")
        rr = float(trade.rr_realized)
        if not math.isfinite(rr):
            raise ValueError("replayed trade contains non-finite realized R")
        feature = features.loc[signal]
        trend = str(feature["trend_regime"])
        if trend not in TREND_REGIMES:
            unmeasured += 1
            continue
        labels = [trend]
        if bool(feature["high_volatility"]):
            labels.append("high_volatility")
        records.append(
            {
                "signal_date": signal.isoformat(),
                "entry_date": entry.isoformat(),
                "exit_date": exit_at.isoformat(),
                "signal_bar_index": signal_index,
                "entry_bar_index": entry_index,
                "exit_bar_index": exit_index,
                "net_realized_r": rr,
                "trend_regime": trend,
                "high_volatility": "high_volatility" in labels,
                "labels": labels,
            }
        )
    return records, unmeasured


def _regime_results(
    records: Sequence[Mapping[str, Any]],
    *,
    strategy_version: str,
    policy_sha256: str,
) -> list[Dict[str, Any]]:
    rows: list[Dict[str, Any]] = []
    for name in REQUIRED_REGIMES:
        values = [
            float(record["net_realized_r"])
            for record in records
            if name in record.get("labels", ())
        ]
        rows.append(
            {
                "regime": name,
                "sample_size": len(values),
                "actual_trade_count": len(values),
                "net_expectancy_r": round(float(np.mean(values)), 4) if values else None,
                "strategy_version": strategy_version,
                "classification_policy_sha256": policy_sha256,
                "metric_basis": "net realized R after saved per-side cost assumption",
                "preregistered_exclusion": False,
                "no_exposure_verified": False,
            }
        )
    return rows


def _stability_results(
    records: Sequence[Mapping[str, Any]],
    frame: pd.DataFrame,
    config: PatternBacktestConfig,
    *,
    strategy_version: str,
    policy_sha256: str,
) -> Dict[str, Any]:
    first_test = max(config.lookback_bars, 30) + STABILITY_TRAINING_BARS
    folds: list[Dict[str, Any]] = []
    boundary_exclusions = 0
    for test_start in range(first_test, len(frame), STABILITY_TEST_BARS):
        test_end = test_start + STABILITY_TEST_BARS - 1
        if test_end >= len(frame):
            break
        train = [record for record in records if record["exit_bar_index"] < test_start]
        in_window = [
            record
            for record in records
            if test_start <= record["signal_bar_index"] <= test_end
        ]
        test = [record for record in in_window if record["exit_bar_index"] <= test_end]
        boundary_exclusions += len(in_window) - len(test)
        train_rr = [float(record["net_realized_r"]) for record in train]
        test_rr = [float(record["net_realized_r"]) for record in test]
        valid = (
            len(train_rr) >= STABILITY_MIN_TRAIN_TRADES
            and len(test_rr) >= STABILITY_MIN_TEST_TRADES
        )
        train_expectancy = float(np.mean(train_rr)) if train_rr else None
        test_expectancy = float(np.mean(test_rr)) if test_rr else None
        degradation = None
        if valid and train_expectancy is not None and train_expectancy > 0 and test_expectancy is not None:
            degradation = max(
                0.0,
                (train_expectancy - test_expectancy) / abs(train_expectancy) * 100,
            )
        folds.append(
            {
                "fold": len(folds) + 1,
                "test_start_bar_index": test_start,
                "test_end_bar_index": test_end,
                "test_start_date": frame.index[test_start].isoformat(),
                "test_end_date": frame.index[test_end].isoformat(),
                "train_trade_count": len(train_rr),
                "test_trade_count": len(test_rr),
                "train_net_expectancy_r": (
                    round(train_expectancy, 4) if train_expectancy is not None else None
                ),
                "net_expectancy_r": (
                    round(test_expectancy, 4) if test_expectancy is not None else None
                ),
                "degradation_pct": round(degradation, 4) if degradation is not None else None,
                "valid": valid,
                "train_trades_sha256": canonical_sha256(train),
                "test_trades_sha256": canonical_sha256(test),
            }
        )

    valid_folds = [fold for fold in folds if fold["valid"]]
    positive = sum((fold.get("net_expectancy_r") or 0) > 0 for fold in valid_folds)
    total = len(valid_folds)
    ratio = positive / total if total else None
    degradations = [fold.get("degradation_pct") for fold in valid_folds]
    degradation_complete = bool(valid_folds) and all(value is not None for value in degradations)
    return {
        "score": round(ratio, 4) if ratio is not None else None,
        "positive_windows": positive,
        "total_windows": total,
        "positive_window_ratio": round(ratio, 4) if ratio is not None else None,
        "max_degradation_pct": (
            round(max(float(value) for value in degradations), 4)
            if degradation_complete
            else None
        ),
        "folds": folds,
        "candidate_window_count": len(folds),
        "cross_boundary_trade_exclusions": boundary_exclusions,
        "strategy_version": strategy_version,
        "window_policy_sha256": policy_sha256,
        "window_policy_preregistered": False,
        "gate_eligible": False,
        "gate_ineligible_reason": (
            "window/regime policy was authored after this historical sample was observed"
        ),
    }


def _replay_saved_strategy(
    source: Mapping[str, Any],
    frame: pd.DataFrame,
) -> tuple[list[PatternBacktestResult], PatternBacktestConfig, Dict[str, Any]]:
    validation = source.get("validation")
    if not isinstance(validation, Mapping):
        raise ValueError("strategy validation contract is missing")
    configuration = validation.get("configuration")
    if not isinstance(configuration, Mapping):
        raise ValueError("strategy configuration is missing")
    config = PatternBacktestConfig(**dict(configuration))
    ticker = str(source.get("ticker") or "").strip().upper()
    if not ticker or config.tickers != [ticker] or config.timeframes != ["1d"]:
        raise ValueError("regime replay requires one matching ticker on the daily timeframe")

    engine = PatternBacktestEngine(fetcher=SimpleNamespace())
    trades = engine._backtest_dataframe(frame.copy(), ticker, "1d", config)
    valid = [trade for trade in trades if trade.valid_for_summary]
    replayed = validate_pattern_evidence(valid, frame, config)
    comparison_keys = (
        "methodology_version",
        "validation_status",
        "promotion_eligible",
        "dependability_label",
        "checks",
        "windows",
        "overall",
        "sample_size",
        "purge_bars",
        "cost_sensitivity",
        "data_hash",
        "configuration",
        "benchmark_buy_hold_pct",
        "benchmark_scope",
        "limitations",
    )
    mismatches = [key for key in comparison_keys if replayed.get(key) != validation.get(key)]
    if mismatches:
        raise ValueError(f"sealed replay differs from saved validation: {','.join(mismatches)}")
    if len(valid) != source.get("sample_size"):
        raise ValueError("sealed replay trade count differs from saved artifact")
    return valid, config, replayed


def build_exact_strategy_regime_stability(
    strategy_backtest_path: Path | str,
    *,
    as_of: Any,
    allowed_snapshot_root: Path | str,
    strategy_source_root: Path | str,
    max_artifact_bytes: int = 10_000_000,
    max_snapshot_bytes: int = 20_000_000,
    snapshot_path_override: Path | str | None = None,
) -> Dict[str, Any]:
    """Build a deterministic, non-promotional regime/stability evidence receipt."""
    trusted_as_of = _parse_date(as_of).isoformat()
    source, frame, bindings = _load_verified_inputs(
        strategy_backtest_path,
        allowed_snapshot_root=allowed_snapshot_root,
        strategy_source_root=strategy_source_root,
        as_of=trusted_as_of,
        max_artifact_bytes=max_artifact_bytes,
        max_snapshot_bytes=max_snapshot_bytes,
        snapshot_path_override=snapshot_path_override,
    )
    trades, config, replayed = _replay_saved_strategy(source, frame)

    regime_policy = {
        "version": REGIME_POLICY_VERSION,
        "trend": (
            "bull when close>=EMA200 and EMA50>EMA200; bear when close<=EMA200 "
            "and EMA50<EMA200; otherwise sideways"
        ),
        "high_volatility": f"Wilder ATR14 / close >= {HIGH_VOLATILITY_ATR_PCT:g}%",
        "feature_timestamp": "signal bar close only",
        "entry_timing": "saved strategy next-open rule",
        "future_regime_relabeling_forbidden": True,
    }
    stability_policy = {
        "version": STABILITY_POLICY_VERSION,
        "training_bars": STABILITY_TRAINING_BARS,
        "test_bars": STABILITY_TEST_BARS,
        "minimum_train_trades": STABILITY_MIN_TRAIN_TRADES,
        "minimum_test_trades": STABILITY_MIN_TEST_TRADES,
        "anchor": "max(saved lookback_bars, 30) + training_bars",
        "windows": "non-overlapping complete test windows; expanding prior history",
        "cross_boundary_trade_action": "exclude trade from test window",
        "rules_refit_per_fold": False,
    }
    policy_sha = canonical_sha256(
        {"regime": regime_policy, "stability": stability_policy}
    )
    records, unmeasured = _trade_records(trades, frame)
    regime_rows = _regime_results(
        records,
        strategy_version=bindings["strategy_version"],
        policy_sha256=policy_sha,
    )
    stability = _stability_results(
        records,
        frame,
        config,
        strategy_version=bindings["strategy_version"],
        policy_sha256=policy_sha,
    )

    builder_path = (
        Path(strategy_source_root).resolve()
        / "src"
        / "research"
        / "regime_stability_evidence.py"
    )
    evidence: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "trusted_as_of": trusted_as_of,
        "research_only": True,
        "gate_eligible": False,
        "promotion_authorized": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "classification": "retrospective_descriptive_only",
        "gate_ineligible_reason": (
            "regime and sequential-window policies were not preregistered before the sealed "
            "historical sample was observed"
        ),
        "bindings": bindings,
        "integrity": {
            "artifact_checksum_verified": True,
            "snapshot_checksum_verified": True,
            "source_data_fingerprint_verified": True,
            "implementation_hashes_verified": True,
            "exact_saved_strategy_replayed": True,
            "replayed_validation_sha256": canonical_sha256(replayed),
            "point_in_time_features_only": True,
            "signal_precedes_entry_verified": True,
            "costed_r_from_saved_execution": True,
            "builder_code_sha256": _sha256_bytes(
                read_bounded_regular_file(
                    builder_path,
                    root=Path(strategy_source_root).resolve(),
                    maximum_bytes=5_000_000,
                    label="regime stability builder source",
                )
            ),
        },
        "policy": {
            "policy_sha256": policy_sha,
            "preregistered_before_sample": False,
            "regime": regime_policy,
            "stability": stability_policy,
        },
        "coverage": {
            "replayed_valid_trade_count": len(trades),
            "classified_trade_count": len(records),
            "warmup_unmeasured_trade_count": unmeasured,
        },
        "regimes": {
            "results": regime_rows,
            "overlap_note": (
                "bull/bear/sideways are mutually exclusive; high_volatility is an overlay"
            ),
            "gate_eligible": False,
        },
        "stability": stability,
    }
    evidence["evidence_sha256"] = canonical_sha256(evidence)
    return evidence


__all__ = [
    "HIGH_VOLATILITY_ATR_PCT",
    "REGIME_POLICY_VERSION",
    "REQUIRED_REGIMES",
    "SCHEMA_VERSION",
    "STABILITY_POLICY_VERSION",
    "build_exact_strategy_regime_stability",
    "point_in_time_regime_features",
]
