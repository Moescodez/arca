"""Independent targeted verification for Stage 1 event evidence."""

from __future__ import annotations

import hashlib
import gzip
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import (
    REPORT_ROOT,
    add_trend_features,
    add_volume_states,
    load_admitted_rth,
    resample_rth,
)
from src.research.advanced_price_action.stage1_spec import build_stage1_spec


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def reference_pivot_counts(frame: pd.DataFrame, left: int = 2, right: int = 2) -> tuple[int, int]:
    """Brute-force reference that does not call the production pivot helpers."""
    high_count = low_count = 0
    high = frame["high"].to_numpy()
    low = frame["low"].to_numpy()
    for index in range(left, len(frame) - right):
        if high[index] > max(high[index-left:index]) and high[index] >= max(high[index+1:index+right+1]):
            high_count += 1
        if low[index] < min(low[index-left:index]) and low[index] <= min(low[index+1:index+right+1]):
            low_count += 1
    return high_count, low_count


def verify_stage1() -> dict[str, Any]:
    spec = build_stage1_spec()
    manifest_path = REPORT_ROOT / "stage1_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checksum_checks = []
    for item in manifest["files"]:
        path = ROOT / item["path"]
        checksum_checks.append({"path": item["path"], "matches": _sha256(path) == item["sha256"]})

    trend_path = REPORT_ROOT / "a_trend_lifecycle/v1/events.jsonl.gz"
    retracement_path = REPORT_ROOT / "b_retracement_reversal/v1/events.jsonl.gz"
    labels_path = REPORT_ROOT / "b_retracement_reversal/v1/outcome_labels.jsonl.gz"
    trend = _read_jsonl(trend_path)
    retracements = _read_jsonl(retracement_path)
    labels = _read_jsonl(labels_path)
    label_ids = {row["event_id"] for row in labels}
    event_ids = [row["event_id"] for row in retracements]
    timestamps_valid = all(
        pd.Timestamp(row["event_start"]) <= pd.Timestamp(row["formation_at"])
        <= pd.Timestamp(row["available_at"])
        for row in trend + retracements
    )

    minute = load_admitted_rth("M2K")
    bars = resample_rth(minute, 5)
    independent_highs = independent_lows = production_highs = production_lows = 0
    for _, segment in bars.groupby("selected_contract", sort=False):
        high_count, low_count = reference_pivot_counts(segment.reset_index(drop=True))
        independent_highs += high_count
        independent_lows += low_count
    production = add_trend_features(add_volume_states(bars, 63), spec)
    production_highs = int(production.confirmed_high_price.notna().sum())
    production_lows = int(production.confirmed_low_price.notna().sum())

    volume_samples = []
    for row in retracements:
        ratio = row["evidence"].get("relative_volume")
        if ratio is None or row["instrument"] != "M2K" or row["timeframe"] != "5m":
            continue
        available = pd.Timestamp(row["available_at"])
        match = production[production.bar_end_utc == available]
        if match.empty:
            continue
        observed = match.iloc[0]
        expected = float(observed.volume) / float(observed.volume_baseline_median)
        volume_samples.append({
            "event_id": row["event_id"], "reported": float(ratio), "reference": expected,
            "absolute_error": abs(float(ratio) - expected),
        })
        if len(volume_samples) == 25:
            break

    result = {
        "schema_version": "advanced_price_action_stage1_reference_v1",
        "spec_sha256_matches": manifest["spec_sha256"] == spec["spec_sha256"],
        "manifest_checksums_pass": all(row["matches"] for row in checksum_checks),
        "checksum_checks": checksum_checks,
        "event_ids_unique": len(event_ids) == len(set(event_ids)),
        "every_event_has_separate_label": set(event_ids) == label_ids,
        "causal_timestamp_order_pass": timestamps_valid,
        "pivot_reference": {
            "instrument": "M2K", "timeframe": "5m",
            "independent_highs": independent_highs, "production_highs": production_highs,
            "independent_lows": independent_lows, "production_lows": production_lows,
            "matches": independent_highs == production_highs and independent_lows == production_lows,
        },
        "relative_volume_reference_samples": volume_samples,
        "relative_volume_samples_pass": bool(volume_samples) and all(
            row["absolute_error"] <= 1e-7 for row in volume_samples
        ),
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    result["passed"] = all((
        result["spec_sha256_matches"], result["manifest_checksums_pass"],
        result["event_ids_unique"], result["every_event_has_separate_label"],
        result["causal_timestamp_order_pass"], result["pivot_reference"]["matches"],
        result["relative_volume_samples_pass"],
    ))
    output = REPORT_ROOT / "j_independent_verification/v1/reference_verification.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    print(json.dumps(verify_stage1(), indent=2))
