"""
Phase BT5 — Edge discovery engine.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

from src.backtest.validation_lab.common import (
    MIN_SOURCE_CONFIDENCE_SCORE,
    MIN_VALIDATED_EDGE_SAMPLES,
    edge_label,
    load_latest_backtest,
    outlier_check,
    timestamp_slug,
    validate_walk_forward_receipt,
)


EDGE_DISCOVERY_SCHEMA_VERSION = "validation_lab_edge_discovery_v2"
REQUIRED_COST_MODEL = "stock_etf_friction_v1"


def _combo_key(sample: Dict, fields: Tuple[str, ...]) -> str:
    return " + ".join(f"{f}={sample.get(f, '?')}" for f in fields)


def _failed_edge_payload(reason: str, error: str) -> Dict[str, Any]:
    return {
        "schema_version": EDGE_DISCOVERY_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "error": error,
        "edge_discovery_status": "insufficient_evidence",
        "edge_validation_gate": {
            "passed": False,
            "walk_forward_receipt_valid": False,
            "source_confidence_valid": False,
            "failure_reasons": [reason],
        },
        "walk_forward_receipt": {"valid": False, "failure_reasons": [reason]},
        "source_confidence": {"passed": False, "score": None},
        "edges_discovered": [],
        "validated_edges": [],
        "weakest_combinations": [],
        "gross_metrics_diagnostic_only": True,
        "requires_human_approval": True,
        "disclaimer": "Candidate edges require manual review — not auto-rule changes.",
    }


def _finite_number(value: Any) -> Optional[float]:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        return None
    return float(value)


def _mean_ci95(values: List[float]) -> Optional[List[float]]:
    if len(values) < 2:
        return None
    mean = statistics.fmean(values)
    margin = 1.96 * statistics.stdev(values) / math.sqrt(len(values))
    return [round(mean - margin, 6), round(mean + margin, 6)]


def _source_confidence_gate(data: Mapping[str, Any]) -> Dict[str, Any]:
    score = _finite_number(data.get("source_confidence_score"))
    valid_range = score is not None and 0 <= score <= 100
    passed = bool(valid_range and score >= MIN_SOURCE_CONFIDENCE_SCORE)
    if score is None:
        reason = "source_confidence_missing_or_invalid"
    elif not valid_range:
        reason = "source_confidence_out_of_range"
    elif score < MIN_SOURCE_CONFIDENCE_SCORE:
        reason = f"source_confidence_below_floor:{score:g}<{MIN_SOURCE_CONFIDENCE_SCORE:g}"
    else:
        reason = None
    return {
        "passed": passed,
        "score": score,
        "minimum_score": MIN_SOURCE_CONFIDENCE_SCORE,
        "failure_reason": reason,
    }


def _backtest_labels_non_overlapping(data: Mapping[str, Any]) -> bool:
    config = data.get("config")
    if not isinstance(config, Mapping):
        return False
    step = config.get("step_bars")
    horizon = data.get("primary_horizon")
    if not (
        isinstance(step, int)
        and not isinstance(step, bool)
        and step > 0
        and isinstance(horizon, int)
        and not isinstance(horizon, bool)
        and horizon > 0
    ):
        return False
    effective_step = step * (2 if config.get("fast") is True else 1)
    return effective_step >= horizon


def run_edge_discovery(
    backtest: Optional[Dict] = None,
    *,
    walk_forward: Optional[Dict] = None,
) -> Dict[str, Any]:
    # An explicitly supplied empty payload must remain empty evidence rather
    # than silently falling back to an unrelated report on disk.
    data = load_latest_backtest() if backtest is None else backtest
    if not isinstance(data, Mapping) or not data:
        return _failed_edge_payload("backtest_missing", "No backtest report found.")
    samples = data.get("samples") or []
    h = f"return_{data.get('primary_horizon', 5)}d"

    receipt = validate_walk_forward_receipt(data, walk_forward)
    source_confidence = _source_confidence_gate(data)
    global_failures = list(receipt["failure_reasons"])
    if source_confidence["failure_reason"]:
        global_failures.append(source_confidence["failure_reason"])
    if data.get("no_lookahead") is not True:
        global_failures.append("backtest_no_lookahead_unverified")
    if data.get("window_end_bounds_outcomes") is not True:
        global_failures.append("backtest_window_end_bound_unverified")
    if not _backtest_labels_non_overlapping(data):
        global_failures.append("backtest_forward_labels_overlap_or_unverified")
    if data.get("cost_model_status") != f"{REQUIRED_COST_MODEL} applied to samples":
        global_failures.append("backtest_cost_model_unverified")
    global_failures = list(dict.fromkeys(global_failures))
    global_gate_passed = not global_failures

    combos: List[Tuple[str, ...]] = [
        ("research_classification", "setup_label"),
        ("setup_label", "risk_status"),
        ("setup_label", "market_regime"),
        ("backtest_edge_label", "setup_label"),
        ("pattern", "volatility_regime"),
    ]

    edges: List[Dict] = []
    for fields in combos:
        groups: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {
                "gross_returns": [],
                "unique_gross": {},
                "costed_returns": {},
                "costed_tickers": set(),
                "all_observations": set(),
                "duplicate_observations": 0,
                "missing_observation_ids": 0,
                "missing_costed_returns": 0,
            }
        )
        for s in samples:
            if not isinstance(s, Mapping):
                continue
            key = _combo_key(s, fields)
            group = groups[key]
            gross_return = _finite_number(s.get(h))
            net_return = _finite_number(s.get("net_return_estimate"))

            if gross_return is not None:
                group["gross_returns"].append(gross_return)

            ticker = s.get("ticker")
            entry_date = s.get("entry_date")
            if not isinstance(ticker, str) or not ticker or not isinstance(entry_date, str) or not entry_date:
                group["missing_observation_ids"] += 1
                continue
            observation_id = (ticker.upper(), entry_date)
            if observation_id in group["all_observations"]:
                group["duplicate_observations"] += 1
                continue
            group["all_observations"].add(observation_id)
            if gross_return is not None:
                group["unique_gross"][observation_id] = gross_return

            cost_model = s.get("cost_model_used")
            cost_confidence = str(s.get("cost_confidence") or "").strip().lower()
            if (
                net_return is None
                or cost_model != REQUIRED_COST_MODEL
                or cost_confidence not in {"medium", "high"}
            ):
                group["missing_costed_returns"] += 1
                continue
            group["costed_returns"][observation_id] = net_return
            group["costed_tickers"].add(ticker.upper())

        for key, group in groups.items():
            gross_returns = list(group["gross_returns"])
            net_returns = list(group["costed_returns"].values())
            if not gross_returns and not net_returns:
                continue
            gross_arr = np.array(gross_returns, dtype=float) if gross_returns else np.array([])
            net_arr = np.array(net_returns, dtype=float) if net_returns else np.array([])
            n = len(net_returns)
            gross_avg = float(gross_arr.mean()) if len(gross_arr) else None
            gross_med = float(np.median(gross_arr)) if len(gross_arr) else None
            gross_win_rate = float((gross_arr > 0).mean()) * 100 if len(gross_arr) else None
            avg = float(net_arr.mean()) if n else None
            med = float(np.median(net_arr)) if n else None
            net_win_rate = float((net_arr > 0).mean()) * 100 if n else None
            interval = _mean_ci95(net_returns)
            outlier = outlier_check(net_returns) if n else False
            median_agrees = bool(
                avg is not None
                and med is not None
                and med > 0
                and abs(avg - med) < 1.5
            )
            unique_observations = len(group["all_observations"])
            complete_costed_coverage = bool(
                unique_observations > 0
                and n == unique_observations
                and group["missing_costed_returns"] == 0
                and group["missing_observation_ids"] == 0
            )
            positive_costed_ci = bool(interval and interval[0] > 0)
            edge_evidence_passed = bool(
                global_gate_passed
                and complete_costed_coverage
                and positive_costed_ci
                and avg is not None
                and avg > 0
                and med is not None
                and med > 0
            )
            label = edge_label(
                n,
                outlier_flag=outlier,
                median_agrees=median_agrees,
                net_expectancy=avg,
                validation_evidence_passed=edge_evidence_passed,
            )
            blockers = list(global_failures)
            if n < MIN_VALIDATED_EDGE_SAMPLES:
                blockers.append(
                    f"costed_sample_floor:{n}<{MIN_VALIDATED_EDGE_SAMPLES}"
                )
            if not complete_costed_coverage:
                blockers.append("costed_sample_coverage_incomplete")
            if avg is None or avg <= 0:
                blockers.append("net_expectancy_not_positive")
            if med is None or med <= 0:
                blockers.append("net_median_not_positive")
            if not positive_costed_ci:
                blockers.append("net_ci_lower_not_positive")
            if outlier:
                blockers.append("net_returns_outlier_driven")
            if not median_agrees:
                blockers.append("net_mean_median_disagree")
            blockers = list(dict.fromkeys(blockers))
            promotion_eligible = label in ("validated edge", "robust edge") and not blockers
            edges.append(
                {
                    "combination": key,
                    # Existing consumers read these names. They now deliberately
                    # expose costed/net results; gross results remain explicit
                    # diagnostics and never drive validation.
                    "sample_size": n,
                    "costed_sample_size": n,
                    "gross_sample_size": len(gross_returns),
                    "unique_observation_count": unique_observations,
                    "duplicate_observation_count": group["duplicate_observations"],
                    "ticker_coverage": len(group["costed_tickers"]),
                    "avg_return": round(avg, 3) if avg is not None else None,
                    "median_return": round(med, 3) if med is not None else None,
                    "win_rate": round(net_win_rate, 1) if net_win_rate is not None else None,
                    "net_avg_return": round(avg, 3) if avg is not None else None,
                    "net_median_return": round(med, 3) if med is not None else None,
                    "net_win_rate": round(net_win_rate, 1) if net_win_rate is not None else None,
                    "net_return_ci95": interval,
                    "gross_avg_return": round(gross_avg, 3) if gross_avg is not None else None,
                    "gross_median_return": round(gross_med, 3) if gross_med is not None else None,
                    "gross_win_rate": round(gross_win_rate, 1) if gross_win_rate is not None else None,
                    "gross_metrics_diagnostic_only": True,
                    "promotion_metric": "net_return_estimate",
                    "outlier_flag": outlier,
                    "edge_label": label,
                    "promotion_eligible": promotion_eligible,
                    "validation_blockers": blockers,
                }
            )

    edges.sort(
        key=lambda e: (
            -(e.get("net_avg_return") if e.get("net_avg_return") is not None else -math.inf),
            -e.get("costed_sample_size", 0),
        )
    )
    validated = [e for e in edges if e.get("promotion_eligible") is True]
    weak = [
        e
        for e in edges
        if e.get("net_avg_return") is not None and e["net_avg_return"] < 0
    ][:10]

    return {
        "schema_version": EDGE_DISCOVERY_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "edge_discovery_status": "validated" if validated else "insufficient_evidence",
        "edge_validation_gate": {
            "passed": bool(global_gate_passed and validated),
            "walk_forward_receipt_valid": receipt["valid"],
            "source_confidence_valid": source_confidence["passed"],
            "failure_reasons": global_failures
            if global_failures
            else ([] if validated else ["no_edge_met_costed_validation_requirements"]),
        },
        "walk_forward_receipt": receipt,
        "source_confidence": source_confidence,
        "edges_discovered": edges[:30],
        "validated_edges": validated[:10],
        "weakest_combinations": weak,
        "minimum_sample_required": MIN_VALIDATED_EDGE_SAMPLES,
        "validated_output_basis": (
            "Unique ticker/date observations with positive costed net returns and confidence interval, "
            "bound to a verified non-overlapping walk-forward receipt."
        ),
        "gross_metrics_diagnostic_only": True,
        "requires_human_approval": True,
        "disclaimer": "Candidate edges require manual review — not auto-rule changes.",
    }


def write_edge_discovery_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"edge_discovery_{ts}.json"
    md_path = REPORTS / f"edge_discovery_{ts}.md"
    csv_path = REPORTS / f"edge_discovery_{ts}.csv"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    gate = payload.get("edge_validation_gate") or {}
    lines = [
        "# Edge Discovery",
        "",
        f"**Validation gate:** {'PASS' if gate.get('passed') is True else 'BLOCKED'}",
        "**Promotion metric:** sample-level net return after modeled costs",
        "*Gross return statistics are diagnostic only.*",
        "",
        "*Research validation only — not profitability claims.*",
        "",
    ]
    if gate.get("passed") is not True:
        lines.append(
            "**Blocked because:** "
            + ", ".join(gate.get("failure_reasons") or ["insufficient evidence"])
        )
        lines.append("")
    for e in payload.get("validated_edges") or []:
        lines.append(
            f"- **{e['combination']}** n={e['sample_size']} avg={e['avg_return']}% "
            f"[{e['edge_label']}]"
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")

    import csv

    edges = payload.get("edges_discovered") or []
    if edges:
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(edges[0].keys()))
            writer.writeheader()
            writer.writerows(edges)

    return {"json": str(json_path), "markdown": str(md_path), "csv": str(csv_path)}


def format_edge_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = ["\nEDGE DISCOVERY (research only)"]
    gate = payload.get("edge_validation_gate") or {}
    if gate.get("passed") is not True:
        lines.append(
            "  ⚠️  Validation blocked: "
            + ", ".join(gate.get("failure_reasons") or ["insufficient evidence"])
        )
    for e in (payload.get("validated_edges") or [])[:5]:
        lines.append(f"  · {e.get('combination')}: avg {e.get('avg_return')}% [{e.get('edge_label')}]")
    for e in (payload.get("weakest_combinations") or [])[:3]:
        lines.append(f"  · WEAK: {e.get('combination')}: avg {e.get('avg_return')}%")
    return "\n".join(lines)
