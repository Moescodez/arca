"""Attach Stage 2–4 outcomes to the append-only registry and seal a manifest."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage234_register import experiment_rows, record_outcomes
from src.research.advanced_price_action.stage234_spec import build_stage234_spec
from src.research.experiment_registry import (
    PATH as REGISTRY_PATH, read_registry, record_spec_outcome_correction,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _outcome(row: pd.Series) -> dict[str, Any]:
    if bool(row.get("survives_holm_and_sample_gate", False)):
        status = "DEVELOPMENT_ASSOCIATION_SURVIVES_HOLM"
    elif bool(row.get("minimum_sample_met", False)):
        status = "NO_ROBUST_DEVELOPMENT_ASSOCIATION"
    else:
        status = "INSUFFICIENT_SAMPLE"
    return {
        "evidence_status": status,
        "event_count": int(row.event_count), "control_count": int(row.control_count),
        "difference": None if pd.isna(row.get("difference")) else float(row.difference),
        "bootstrap_sign_p": None if pd.isna(row.get("bootstrap_sign_p")) else float(row.bootstrap_sign_p),
        "holm_adjusted_p": None if pd.isna(row.get("holm_adjusted_p")) else float(row.holm_adjusted_p),
        "validation_and_holdout_accessed": False,
    }


def build_outcomes() -> dict[str, dict[str, Any]]:
    outcomes: dict[str, dict[str, Any]] = {}
    levels = pd.read_csv(REPORT_ROOT / "e_levels_and_emas/v1/matched_comparisons.csv")
    for row in levels.itertuples(index=False):
        key = f"apa-stage2-{row.instrument}-5m-{row.level_name.lower()}-{row.family.lower()}-v1"
        outcomes[key] = _outcome(pd.Series(row._asdict()))
    outcomes["apa-stage2-order-flow-capability-v1"] = {
        "evidence_status": "BLOCKED_MISSING_TRUE_ORDER_FLOW_DATA",
        "bar_proxies_relabelled": False, "validation_and_holdout_accessed": False,
    }
    candles = pd.read_csv(REPORT_ROOT / "f_candlesticks/v1/matched_comparisons.csv")
    for row in candles.itertuples(index=False):
        key = f"apa-stage3-candle-{row.instrument}-{row.timeframe}-{row.pattern.lower()}-v1"
        outcomes[key] = _outcome(pd.Series(row._asdict()))
    charts = pd.read_csv(REPORT_ROOT / "g_chart_patterns/v1/matched_comparisons.csv")
    for row in charts.itertuples(index=False):
        key = f"apa-stage3-chart-{row.instrument}-5m-{row.pattern.lower()}-v1"
        outcomes[key] = _outcome(pd.Series(row._asdict()))
    stage4 = json.loads((REPORT_ROOT / "i_research_integration/v2_stage4/results.json").read_text())
    outcomes["apa-stage4-m2k-fixed-q2-feature-attribution-v1"] = {
        "evidence_status": "NO_ROBUST_DEVELOPMENT_ASSOCIATION",
        "trades_attributed": stage4["trades_attributed"],
        "comparisons": stage4["comparisons"], "robust_associations": stage4["robust_associations"],
        "new_strategy_or_exit_variants_run": 0, "validation_and_holdout_accessed": False,
    }
    expected = {row["strategy_id"] for row in experiment_rows()}
    if set(outcomes) != expected:
        raise RuntimeError(f"outcome coverage mismatch missing={sorted(expected-set(outcomes))} extra={sorted(set(outcomes)-expected)}")
    return outcomes


def finalize_stage234() -> dict[str, Any]:
    spec = build_stage234_spec()
    recorded_at = datetime.now(timezone.utc).isoformat()
    recorded = record_outcomes(build_outcomes(), recorded_at=recorded_at)
    registry = read_registry()
    corrections_added = 0
    for row in experiment_rows():
        strategy_id = row["strategy_id"]
        if not strategy_id.startswith("apa-stage3-"):
            continue
        result_rows = [item for item in registry if item.get("event_type") == "experiment_outcome"
                       and item.get("strategy_id") == strategy_id
                       and item.get("spec_sha256") == spec["spec_sha256"]]
        if len(result_rows) < 2:
            continue
        replacement = result_rows[-1]["result_sha256"]
        existing = {(item.get("superseded_result_sha256"), item.get("replacement_result_sha256"))
                    for item in registry if item.get("event_type") == "experiment_outcome_correction"
                    and item.get("strategy_id") == strategy_id}
        for prior in result_rows[:-1]:
            pair = (prior["result_sha256"], replacement)
            if pair in existing:
                continue
            corrections_added += record_spec_outcome_correction(
                strategy_id=strategy_id, spec_sha256=spec["spec_sha256"],
                superseded_result_sha256=pair[0], replacement_result_sha256=pair[1],
                reason=("Corrected Stage 3 matched controls to use the previous completed bar's trend, "
                        "as frozen, instead of the candidate bar's current trend."),
                source="src/research/advanced_price_action/stage3_patterns.py",
                recorded_at=recorded_at,
            )
            registry = read_registry()
    paths = [
        REPORT_ROOT / "e_levels_and_emas/v1/events.jsonl.gz",
        REPORT_ROOT / "e_levels_and_emas/v1/outcome_labels.jsonl.gz",
        REPORT_ROOT / "e_levels_and_emas/v1/summary.csv",
        REPORT_ROOT / "e_levels_and_emas/v1/matched_comparisons.csv",
        REPORT_ROOT / "e_levels_and_emas/v1/native_181_vs_186_reconciliation.json",
        REPORT_ROOT / "d_order_flow/v1/capability.json",
        REPORT_ROOT / "f_candlesticks/v1/events.jsonl.gz",
        REPORT_ROOT / "f_candlesticks/v1/outcome_labels.jsonl.gz",
        REPORT_ROOT / "f_candlesticks/v1/summary.csv",
        REPORT_ROOT / "f_candlesticks/v1/matched_comparisons.csv",
        REPORT_ROOT / "g_chart_patterns/v1/events.jsonl.gz",
        REPORT_ROOT / "g_chart_patterns/v1/outcome_labels.jsonl.gz",
        REPORT_ROOT / "g_chart_patterns/v1/summary.csv",
        REPORT_ROOT / "g_chart_patterns/v1/matched_comparisons.csv",
        REPORT_ROOT / "stage3_results.json",
        REPORT_ROOT / "i_research_integration/v2_stage4/m2k_fixed_q2_3r_attributed_ledger.csv",
        REPORT_ROOT / "i_research_integration/v2_stage4/feature_comparisons.csv",
        REPORT_ROOT / "i_research_integration/v2_stage4/feature_comparisons.json",
        REPORT_ROOT / "i_research_integration/v2_stage4/results.json",
        REPORT_ROOT / "j_independent_verification/v2_stage234/verification_receipt.json",
        REPORT_ROOT / "AUTONOMOUS_RESEARCH_SUMMARY.md",
        ROOT / "src/research/advanced_price_action/stage234_spec.py",
        ROOT / "src/research/advanced_price_action/stage234_common.py",
        ROOT / "src/research/advanced_price_action/stage234_register.py",
        ROOT / "src/research/advanced_price_action/stage2_market_structure.py",
        ROOT / "src/research/advanced_price_action/stage3_patterns.py",
        ROOT / "src/research/advanced_price_action/stage4_integration.py",
        ROOT / "src/research/advanced_price_action/stage234_verify.py",
        ROOT / "src/research/advanced_price_action/stage234_finalize.py",
        REGISTRY_PATH,
    ]
    paths.extend(ROOT / "tests" / f"test_advanced_price_action_{letter}.py" for letter in "defgij")
    registry = read_registry()
    registrations = [row for row in registry if row.get("event_type") == "experiment_registration"
                     and row.get("spec_sha256") == spec["spec_sha256"]]
    outcomes = [row for row in registry if row.get("event_type") == "experiment_outcome"
                and row.get("spec_sha256") == spec["spec_sha256"]]
    corrections = [row for row in registry if row.get("event_type") == "experiment_outcome_correction"
                   and row.get("spec_sha256") == spec["spec_sha256"]]
    manifest = {
        "schema_version": "advanced_price_action_stage234_manifest_v1",
        "spec_sha256": spec["spec_sha256"],
        "experiment_registry": {"registrations": len(registrations),
                                "outcomes": len({row["strategy_id"] for row in outcomes}),
                                "outcome_events": len(outcomes), "correction_events": len(corrections),
                                "ledger_tip_checksum": registry[-1]["event_checksum"]},
        "files": [{"path": str(path.relative_to(ROOT)), "bytes": path.stat().st_size,
                   "sha256": _sha256(path)} for path in paths],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    path = REPORT_ROOT / "stage234_manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"recorded": recorded["recorded"], "corrections_added": corrections_added,
            "registrations": len(registrations),
            "unique_outcomes": len({row["strategy_id"] for row in outcomes}),
            "outcome_events": len(outcomes), "manifest_sha256": _sha256(path)}


if __name__ == "__main__":
    print(json.dumps(finalize_stage234(), indent=2, sort_keys=True))
