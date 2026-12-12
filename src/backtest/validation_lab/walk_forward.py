"""
Phase BT2 — Walk-forward validation (train / validation / out-of-sample).
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import datetime, timezone
from typing import Any, Dict

import pandas as pd

from src.backtest.validation_lab.common import (
    RESEARCH_BOARD_SCHEMA_VERSION,
    STRATEGY_CONTRACT_ID,
    WALK_FORWARD_SCHEMA_VERSION,
    ValidationLabConfig,
    canonical_payload_sha256,
    timestamp_slug,
    validation_strategy_identity_hash,
    validation_subject_hash,
)
from src.backtest.validation_lab.research_board_backtest import run_research_board_backtest
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher


REQUIRED_FOLDS = ("train", "validation", "out_of_sample")
MIN_TOTAL_SAMPLES = 30
MIN_OUT_OF_SAMPLE_SAMPLES = 15


def _mean_ci95(values: list[float]) -> tuple[float | None, float | None]:
    """Return a deterministic normal-approximation CI for independent samples."""
    if len(values) < 2:
        return None, None
    mean = statistics.fmean(values)
    standard_error = statistics.stdev(values) / math.sqrt(len(values))
    margin = 1.96 * standard_error
    return round(mean - margin, 6), round(mean + margin, 6)


def _date_splits(df: pd.DataFrame, embargo_bars: int = 0) -> Dict[str, tuple[str, str]]:
    """Return disjoint chronological folds separated by a purge embargo.

    The embargo is removed from the end of train and validation.  This keeps
    their longest forward label from touching the next fold.  Invalid or
    reversed folds are rejected instead of being emitted as zero-sample
    validation evidence.
    """
    dates = df.index
    n = len(dates)
    if n < 3:
        raise ValueError("At least three dated bars are required for chronological folds")
    if embargo_bars < 0:
        raise ValueError("embargo_bars must be nonnegative")
    t1 = int(n * 0.4)
    t2 = int(n * 0.7)
    train_end = t1 - embargo_bars
    validation_start = t1 + 1
    validation_end = t2 - embargo_bars
    out_of_sample_start = t2 + 1
    if train_end < 0 or validation_end < validation_start or out_of_sample_start >= n:
        raise ValueError(
            "History is too short for nonempty train/validation/out-of-sample "
            f"folds with a {embargo_bars}-bar embargo"
        )
    splits = {
        "train": (str(dates[0])[:10], str(dates[train_end])[:10]),
        "validation": (str(dates[validation_start])[:10], str(dates[validation_end])[:10]),
        "out_of_sample": (str(dates[t2 + 1])[:10], str(dates[-1])[:10]),
    }
    if not (
        splits["train"][0] <= splits["train"][1] < splits["validation"][0]
        <= splits["validation"][1] < splits["out_of_sample"][0]
        <= splits["out_of_sample"][1]
    ):
        raise ValueError("Chronological folds must be nonempty and disjoint")
    return splits


def _failed_validation_payload(
    *,
    reason: str,
    error: str,
    embargo_bars: int | None = None,
    windows: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Build a fail-closed result that cannot be mistaken for flat returns."""
    payload = {
        "schema_version": WALK_FORWARD_SCHEMA_VERSION,
        "backtest_schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "strategy_identity_hash": validation_strategy_identity_hash(),
        "validation_subject_hash": None,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "error": error,
        "windows": windows or {},
        "train_performance": None,
        "validation_performance": None,
        "out_of_sample_performance": None,
        "degradation_ratio": None,
        "oos_degradation": None,
        "consistency_score": None,
        "robustness_label": "insufficient",
        "validation_status": "insufficient_evidence",
        "validation_gate": {
            "passed": False,
            "failure_reasons": [reason],
            "required_folds": list(REQUIRED_FOLDS),
            "minimum_total_samples": MIN_TOTAL_SAMPLES,
            "minimum_out_of_sample_samples": MIN_OUT_OF_SAMPLE_SAMPLES,
        },
        "no_future_leakage": True,
        "embargo_bars": embargo_bars,
        "frozen_inputs": True,
        "validation_scope": (
            "Fixed-rule chronological forward-label replay; no learned model or "
            "option-contract simulation."
        ),
        "promotion_allowed": False,
    }
    payload["receipt_hash"] = canonical_payload_sha256(payload)
    return payload


def run_walk_forward_validate(config: ValidationLabConfig) -> Dict[str, Any]:
    fetcher = YahooDataFetcher()
    windows: Dict[str, Any] = {}
    primary_ticker = config.tickers[0] if config.tickers else "SPY"
    df = fetcher.get_data(primary_ticker, config.period)
    if df is None or df.empty:
        return _failed_validation_payload(
            reason="primary_history_unavailable",
            error=f"No OHLCV for {primary_ticker}",
        )

    if len(df) < 10:
        return _failed_validation_payload(
            reason="history_too_short_for_chronological_folds",
            error="Insufficient history for chronological partitions",
        )
    frames = {primary_ticker: df}
    for ticker in config.tickers[1:]:
        frames[ticker] = fetcher.get_data(ticker, config.period)
    embargo = min(max(config.horizons or [60]), max(0, int(len(df)*.3)-2))
    try:
        splits = _date_splits(df, embargo)
    except ValueError as exc:
        return _failed_validation_payload(
            reason="fold_construction_failed",
            error=str(exc),
            embargo_bars=embargo,
        )

    max_horizon = max(config.horizons or [60])
    # ``run_research_board_backtest`` doubles the supplied step in fast mode.
    # Use a large enough input step that forward labels cannot overlap and be
    # miscounted as independent observations.
    observer_step = max(config.step_bars, math.ceil(max_horizon / 2))
    effective_step = observer_step * 2
    for name, (start, end) in splits.items():
        wcfg = ValidationLabConfig(
            tickers=config.tickers,
            period=config.period,
            start=start,
            end=end,
            horizons=config.horizons,
            fast=True,
            skip_news=config.skip_news,
            max_samples=config.max_samples or (50 if config.fast else 200),
            step_bars=observer_step,
        )
        result = run_research_board_backtest(wcfg, frames=frames)
        agg = (result.get("aggregates") or {}).get("research_classification") or []
        sample_count = int(result.get("sample_count") or 0)
        gross_avg_ret = None
        aggregate_count = sum(int(row.get("count") or 0) for row in agg)
        if aggregate_count:
            gross_avg_ret = (
                sum(r.get("avg_return", 0) * r.get("count", 0) for r in agg)
                / aggregate_count
            )
        net_returns: list[float] = []
        invalid_net_return_count = 0
        for sample in result.get("samples", []):
            raw_value = sample.get("net_return_estimate")
            if raw_value is None:
                continue
            try:
                value = float(raw_value)
            except (TypeError, ValueError):
                invalid_net_return_count += 1
                continue
            if isinstance(raw_value, bool) or not math.isfinite(value):
                invalid_net_return_count += 1
                continue
            net_returns.append(value)
        avg_ret = statistics.fmean(net_returns) if net_returns else None
        ci_low, ci_high = _mean_ci95(net_returns)
        windows[name] = {
            "start": start,
            "end": end,
            "sample_count": sample_count,
            "avg_forward_return": round(avg_ret, 3) if avg_ret is not None else None,
            "gross_avg_forward_return_diagnostic": (
                round(gross_avg_ret, 3) if gross_avg_ret is not None else None
            ),
            "net_return_ci95": [ci_low, ci_high]
            if ci_low is not None and ci_high is not None
            else None,
            "costed_return_sample_count": len(net_returns),
            "invalid_costed_return_count": invalid_net_return_count,
            "costed_sample_coverage_complete": (
                len(net_returns) == sample_count and invalid_net_return_count == 0
            ),
            "classification_breakdown": agg,
        }

    counts = {name: int((windows.get(name) or {}).get("sample_count") or 0) for name in REQUIRED_FOLDS}
    total_n = sum(counts.values())
    failure_reasons = [f"empty_fold:{name}" for name, count in counts.items() if count == 0]
    if counts["out_of_sample"] < MIN_OUT_OF_SAMPLE_SAMPLES:
        failure_reasons.append(
            "out_of_sample_sample_floor:"
            f"{counts['out_of_sample']}<{MIN_OUT_OF_SAMPLE_SAMPLES}"
        )
    if total_n < MIN_TOTAL_SAMPLES:
        failure_reasons.append(f"total_sample_floor:{total_n}<{MIN_TOTAL_SAMPLES}")
    for name in REQUIRED_FOLDS:
        row = windows.get(name) or {}
        if row.get("invalid_costed_return_count"):
            failure_reasons.append(f"{name}_costed_return_nonfinite_or_invalid")
        if row.get("costed_return_sample_count") != counts[name]:
            failure_reasons.append(
                f"{name}_costed_sample_coverage:"
                f"{row.get('costed_return_sample_count', 0)}!={counts[name]}"
            )

    train_r = windows.get("train", {}).get("avg_forward_return")
    val_r = windows.get("validation", {}).get("avg_forward_return")
    oos_r = windows.get("out_of_sample", {}).get("avg_forward_return")
    missing_metrics = [
        name
        for name, value in (
            ("train", train_r),
            ("validation", val_r),
            ("out_of_sample", oos_r),
        )
        if value is None
    ]
    failure_reasons.extend(f"missing_return_metric:{name}" for name in missing_metrics)
    for name, value in (("validation", val_r), ("out_of_sample", oos_r)):
        if value is not None and value <= 0:
            failure_reasons.append(f"{name}_net_return_not_positive")
        interval = windows.get(name, {}).get("net_return_ci95")
        if not (
            isinstance(interval, list)
            and len(interval) == 2
            and interval[0] is not None
            and interval[0] > 0
        ):
            failure_reasons.append(f"{name}_ci_lower_not_positive")
    validation_gate_passed = not failure_reasons

    deg = round(val_r - train_r, 3) if validation_gate_passed else None
    oos_deg = round(oos_r - train_r, 3) if validation_gate_passed else None
    published_train_r = train_r if validation_gate_passed else None
    published_val_r = val_r if validation_gate_passed else None
    published_oos_r = oos_r if validation_gate_passed else None

    if not validation_gate_passed:
        robustness = "insufficient"
    elif oos_deg is not None and deg is not None and (oos_deg < -2.0 or deg < -2.0):
        robustness = "overfit"
    elif oos_deg is not None and abs(oos_deg) > 1.5:
        robustness = "unstable"
    elif (
        oos_r is not None
        and val_r is not None
        and oos_r > 0
        and val_r > 0
        and total_n >= MIN_TOTAL_SAMPLES
    ):
        robustness = "promising"
    else:
        robustness = "developing"

    payload = {
        "schema_version": WALK_FORWARD_SCHEMA_VERSION,
        "backtest_schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "strategy_identity_hash": validation_strategy_identity_hash(),
        "validation_subject_hash": validation_subject_hash(config),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "windows": windows,
        # Invalid folds retain diagnostic averages inside ``windows`` but do
        # not publish top-level performance fields consumed as OOS evidence.
        "train_performance": published_train_r,
        "validation_performance": published_val_r,
        "out_of_sample_performance": published_oos_r,
        "degradation_ratio": deg,
        "oos_degradation": oos_deg,
        "consistency_score": (
            round(max(0, min(100, 100 - abs(oos_deg) * 10)), 1)
            if oos_deg is not None
            else None
        ),
        "robustness_label": robustness,
        "validation_status": "complete" if validation_gate_passed else "insufficient_evidence",
        "validation_gate": {
            "passed": validation_gate_passed,
            "failure_reasons": failure_reasons,
            "required_folds": list(REQUIRED_FOLDS),
            "observed_fold_samples": counts,
            "observed_total_samples": total_n,
            "minimum_total_samples": MIN_TOTAL_SAMPLES,
            "minimum_out_of_sample_samples": MIN_OUT_OF_SAMPLE_SAMPLES,
            "requires_positive_costed_validation_and_oos_return": True,
            "requires_positive_validation_and_oos_ci95_lower_bound": True,
            "maximum_forward_horizon_bars": max_horizon,
            "effective_sample_step_bars": effective_step,
            "forward_labels_non_overlapping": effective_step >= max_horizon,
        },
        "no_future_leakage": True,
        "embargo_bars": embargo,
        "frozen_inputs": True,
        "validation_scope": "Fixed-rule chronological forward-label replay; no learned model or option-contract simulation.",
        "promotion_allowed": False,
    }
    payload["receipt_hash"] = canonical_payload_sha256(payload)
    return payload


def write_walk_forward_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"walk_forward_validation_{ts}.json"
    md_path = REPORTS / f"walk_forward_validation_{ts}.md"
    csv_path = REPORTS / f"walk_forward_validation_{ts}.csv"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        "# Walk-Forward Validation",
        "",
        f"**Robustness:** {payload.get('robustness_label')}",
        f"**Validation gate:** {'PASS' if (payload.get('validation_gate') or {}).get('passed') is True else 'BLOCKED'}",
        f"**Train / Val / OOS return:** {payload.get('train_performance')} / "
        f"{payload.get('validation_performance')} / {payload.get('out_of_sample_performance')}",
        f"**OOS degradation:** {payload.get('oos_degradation')}",
    ]
    gate = payload.get("validation_gate") or {}
    if gate.get("observed_fold_samples"):
        lines.append(f"**Fold samples:** {gate.get('observed_fold_samples')}")
    if gate.get("passed") is not True:
        lines.append(
            "**Blocked because:** "
            + ", ".join(gate.get("failure_reasons") or ["insufficient evidence"])
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")

    import csv

    rows = []
    for name, w in (payload.get("windows") or {}).items():
        rows.append(
            {
                "window": name,
                "start": w.get("start"),
                "end": w.get("end"),
                "samples": w.get("sample_count"),
                "avg_return": w.get("avg_forward_return"),
            }
        )
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        if rows:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    return {"json": str(json_path), "markdown": str(md_path), "csv": str(csv_path)}


def format_walk_forward_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    text = (
        f"\nWALK-FORWARD VALIDATION\n"
        f"Robustness: {payload.get('robustness_label')}\n"
        f"Train/Val/OOS: {payload.get('train_performance')} / "
        f"{payload.get('validation_performance')} / {payload.get('out_of_sample_performance')}\n"
        f"OOS degradation: {payload.get('oos_degradation')}"
    )
    gate = payload.get("validation_gate") or {}
    if gate.get("passed") is not True:
        text += "\nValidation gate: BLOCKED — " + ", ".join(
            gate.get("failure_reasons") or ["insufficient evidence"]
        )
    return text
