"""Cross-domain Stage 1 comparisons with session-cluster uncertainty."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage1_spec import build_stage1_spec


EVENTS_PATH = REPORT_ROOT / "b_retracement_reversal/v1/events.jsonl.gz"
LABELS_PATH = REPORT_ROOT / "b_retracement_reversal/v1/outcome_labels.jsonl.gz"
OUTPUT_ROOT = REPORT_ROOT / "i_research_integration/v1"
BOOTSTRAP_DRAWS = 2_000
BOOTSTRAP_SEED = 1_729


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def load_joined_events() -> pd.DataFrame:
    labels = {row["event_id"]: row for row in _read_jsonl(LABELS_PATH)}
    rows: list[dict[str, Any]] = []
    for event in _read_jsonl(EVENTS_PATH):
        label = labels[event["event_id"]]
        if label["censored"]:
            continue
        evidence = event["evidence"]
        rows.append({
            "event_id": event["event_id"],
            "instrument": event["instrument"],
            "timeframe": event["timeframe"],
            "family": event["family"],
            "bucket": evidence.get("bucket", "CONFIRMED_REVERSAL"),
            "abnormal_opposing_volume": bool(evidence.get("abnormal_opposing_volume", False)),
            "session": evidence["session_end_date"],
            "continuation_success": float(label["continuation_success"]),
            "reversal_success": float(label["reversal_success"]),
            "signed_return_atr": float(label["signed_return_atr"]),
        })
    return pd.DataFrame(rows)


def _cluster_difference(
    left: pd.DataFrame,
    right: pd.DataFrame,
    metric: str,
    *,
    seed: int,
) -> dict[str, Any]:
    observed = float(left[metric].mean() - right[metric].mean())
    sessions = np.array(sorted(set(left.session) | set(right.session)))
    session_index = {session: index for index, session in enumerate(sessions)}
    left_sum = np.zeros(len(sessions), dtype=float)
    left_count = np.zeros(len(sessions), dtype=float)
    right_sum = np.zeros(len(sessions), dtype=float)
    right_count = np.zeros(len(sessions), dtype=float)
    for session, group in left.groupby("session"):
        position = session_index[session]
        left_sum[position] = float(group[metric].sum())
        left_count[position] = len(group)
    for session, group in right.groupby("session"):
        position = session_index[session]
        right_sum[position] = float(group[metric].sum())
        right_count[position] = len(group)
    rng = np.random.default_rng(seed)
    sampled = rng.integers(0, len(sessions), size=(BOOTSTRAP_DRAWS, len(sessions)))
    left_denominator = left_count[sampled].sum(axis=1)
    right_denominator = right_count[sampled].sum(axis=1)
    valid = (left_denominator > 0) & (right_denominator > 0)
    values = (
        left_sum[sampled].sum(axis=1)[valid] / left_denominator[valid]
        - right_sum[sampled].sum(axis=1)[valid] / right_denominator[valid]
    )
    if not len(values):
        return {"difference": observed, "ci95": [None, None], "bootstrap_sign_p": None}
    less_or_equal = (np.count_nonzero(values <= 0) + 1) / (len(values) + 1)
    greater_or_equal = (np.count_nonzero(values >= 0) + 1) / (len(values) + 1)
    return {
        "difference": round(observed, 8),
        "ci95": [round(float(np.quantile(values, 0.025)), 8),
                 round(float(np.quantile(values, 0.975)), 8)],
        "bootstrap_sign_p": round(min(1.0, 2 * min(less_or_equal, greater_or_equal)), 8),
    }


def _comparison(
    frame: pd.DataFrame,
    *,
    comparison_id: str,
    left_name: str,
    right_name: str,
    left_mask: Callable[[pd.DataFrame], pd.Series],
    right_mask: Callable[[pd.DataFrame], pd.Series],
    metric: str,
    instrument: str,
    timeframe: str,
    seed: int,
) -> dict[str, Any]:
    subset = frame.loc[(frame.instrument == instrument) & (frame.timeframe == timeframe)]
    left, right = subset.loc[left_mask(subset)], subset.loc[right_mask(subset)]
    enough = (
        len(left) >= 30 and len(right) >= 30
        and left.session.nunique() >= 20 and right.session.nunique() >= 20
    )
    effect = _cluster_difference(left, right, metric, seed=seed) if len(left) and len(right) else {
        "difference": None, "ci95": [None, None], "bootstrap_sign_p": None,
    }
    return {
        "comparison_id": comparison_id,
        "instrument": instrument,
        "timeframe": timeframe,
        "metric": metric,
        "left_group": left_name,
        "right_group": right_name,
        "left_events": len(left),
        "right_events": len(right),
        "left_sessions": int(left.session.nunique()),
        "right_sessions": int(right.session.nunique()),
        "left_mean": round(float(left[metric].mean()), 8) if len(left) else None,
        "right_mean": round(float(right[metric].mean()), 8) if len(right) else None,
        **effect,
        "minimum_sample_met": enough,
    }


def _holm(rows: list[dict[str, Any]], alpha: float = 0.05) -> None:
    valid = sorted(
        ((index, row["bootstrap_sign_p"]) for index, row in enumerate(rows)
         if row["bootstrap_sign_p"] is not None),
        key=lambda pair: pair[1],
    )
    previous = 0.0
    m = len(valid)
    for rank, (index, raw) in enumerate(valid):
        adjusted = min(1.0, max(previous, raw * (m - rank)))
        rows[index]["holm_adjusted_p"] = round(adjusted, 8)
        previous = adjusted
    for row in rows:
        row.setdefault("holm_adjusted_p", None)
        row["evidence_status"] = (
            "DEVELOPMENT_ASSOCIATION_SURVIVES_HOLM"
            if row["minimum_sample_met"] and row["holm_adjusted_p"] is not None
            and row["holm_adjusted_p"] < alpha
            else "INSUFFICIENT_OR_NOT_ROBUST"
        )


def run_integration() -> dict[str, Any]:
    spec = build_stage1_spec()
    frame = load_joined_events()
    rows: list[dict[str, Any]] = []
    definitions = [
        {
            "id": "retracement_30_50_opposing_volume_v1",
            "left_name": "30-50% + abnormal opposing volume",
            "right_name": "30-50% without abnormal opposing volume",
            "left": lambda data: (data.family == "RETRACEMENT_BUCKET_ENTRY") &
                (data.bucket == "REVERSAL_WARNING") & data.abnormal_opposing_volume,
            "right": lambda data: (data.family == "RETRACEMENT_BUCKET_ENTRY") &
                (data.bucket == "REVERSAL_WARNING") & ~data.abnormal_opposing_volume,
            "metric": "reversal_success",
        },
        {
            "id": "ordinary_pullback_continuation_v1",
            "left_name": "20-30% ordinary pullback",
            "right_name": "30-50% reversal warning",
            "left": lambda data: (data.family == "RETRACEMENT_BUCKET_ENTRY") &
                (data.bucket == "ORDINARY"),
            "right": lambda data: (data.family == "RETRACEMENT_BUCKET_ENTRY") &
                (data.bucket == "REVERSAL_WARNING"),
            "metric": "continuation_success",
        },
        {
            "id": "combined_reversal_confirmation_v1",
            "left_name": "confirmed structure-break reversal",
            "right_name": "unconfirmed 30-50% warning",
            "left": lambda data: data.family == "CONFIRMED_REVERSAL",
            "right": lambda data: (data.family == "RETRACEMENT_BUCKET_ENTRY") &
                (data.bucket == "REVERSAL_WARNING"),
            "metric": "reversal_success",
        },
    ]
    seed = BOOTSTRAP_SEED
    for instrument in spec["instruments"]:
        for minutes in spec["timeframes_minutes"]:
            timeframe = "1d" if minutes == 390 else "1h" if minutes == 60 else f"{minutes}m"
            for definition in definitions:
                rows.append(_comparison(
                    frame, comparison_id=definition["id"],
                    left_name=definition["left_name"], right_name=definition["right_name"],
                    left_mask=definition["left"], right_mask=definition["right"],
                    metric=definition["metric"], instrument=instrument,
                    timeframe=timeframe, seed=seed,
                ))
                seed += 1
    _holm(rows)
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUTPUT_ROOT / "hypothesis_comparisons.csv", index=False)
    payload = {
        "schema_version": "advanced_price_action_integration_v1",
        "spec_sha256": spec["spec_sha256"],
        "bootstrap": {"unit": "RTH session", "draws": BOOTSTRAP_DRAWS,
                      "base_seed": BOOTSTRAP_SEED},
        "multiple_testing": {"method": "Holm", "family_size": sum(
            row["bootstrap_sign_p"] is not None for row in rows)},
        "comparisons": rows,
        "robust_development_associations": sum(
            row["evidence_status"] == "DEVELOPMENT_ASSOCIATION_SURVIVES_HOLM" for row in rows),
        "interpretation": (
            "Development-only association screening; neither nominal nor Holm-adjusted "
            "significance establishes tradable profitability or independent confirmation."
        ),
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    (OUTPUT_ROOT / "hypothesis_comparisons.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return payload


if __name__ == "__main__":
    result = run_integration()
    print(json.dumps({
        "comparisons": len(result["comparisons"]),
        "holm_family": result["multiple_testing"]["family_size"],
        "robust_development_associations": result["robust_development_associations"],
    }, indent=2))
