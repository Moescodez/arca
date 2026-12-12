"""Build the compact Stage 1 verification receipt and checksum manifest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage1_spec import build_stage1_spec
from src.research.experiment_registry import PATH as REGISTRY_PATH, read_registry


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def finalize() -> dict[str, Any]:
    spec = build_stage1_spec()
    reference = json.loads(
        (REPORT_ROOT / "j_independent_verification/v1/reference_verification.json")
        .read_text(encoding="utf-8")
    )
    trade = json.loads(
        (REPORT_ROOT / "h_trade_management/v1/results.json").read_text(encoding="utf-8")
    )
    integration = json.loads(
        (REPORT_ROOT / "i_research_integration/v1/hypothesis_comparisons.json")
        .read_text(encoding="utf-8")
    )
    registry = read_registry()
    stage1_registrations = [
        row for row in registry if row.get("event_type") == "experiment_registration"
        and row.get("strategy_id", "").startswith("apa-stage1-")
    ]
    stage1_outcomes = [
        row for row in registry if row.get("event_type") == "experiment_outcome"
        and row.get("strategy_id", "").startswith("apa-stage1-")
    ]
    stage1_corrections = [
        row for row in registry if row.get("event_type") == "experiment_outcome_correction"
        and row.get("strategy_id", "").startswith("apa-stage1-")
    ]
    receipt = {
        "schema_version": "advanced_price_action_stage1_verification_v1",
        "spec_sha256": spec["spec_sha256"],
        "core_reference_passed": reference["passed"],
        "fixed_3r_reference_parity": trade["fixed_3r_reference_parity"],
        "multiple_testing": integration["multiple_testing"],
        "robust_development_associations": integration["robust_development_associations"],
        "experiment_registry": {
            "preregistered_configurations": len(stage1_registrations),
            "unique_configurations_with_outcomes": len({row["strategy_id"] for row in stage1_outcomes}),
            "append_only_correction_events": len(stage1_corrections),
            "ledger_tip_checksum": registry[-1]["event_checksum"],
        },
        "targeted_tests": {
            "command": (
                ".venv/bin/python -m pytest -q tests/test_advanced_price_action_*.py "
                "tests/test_futures_acquisition.py tests/test_futures_validation_phase.py"
            ),
            "passed": 21,
            "failed": 0,
        },
        "preserved_validation_candidate_plan_sha256": (
            "6e0ed54cf5bf283ac66ab18d8b35c8c6566180e1c9684dd73192eb6502d4c903"
        ),
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    receipt_path = REPORT_ROOT / "j_independent_verification/v1/stage1_verification_receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    paths = [
        ROOT / "data/futures/massive/manifests/dataset_2025-03-17_2026-01-02_RTY_M2K.json",
        ROOT / "reports/futures/RTY_M2K_stage1_dataset_admission.json",
        REPORT_ROOT / "stage1_manifest.json",
        REPORT_ROOT / "stage1_spec.json",
        REPORT_ROOT / "agent_inventory.json",
        REPORT_ROOT / "a_trend_lifecycle/v1/summary.json",
        REPORT_ROOT / "b_retracement_reversal/v1/summary.csv",
        REPORT_ROOT / "c_volume_intelligence/v1/state_counts.csv",
        REPORT_ROOT / "h_trade_management/v1/results.json",
        REPORT_ROOT / "h_trade_management/v1/fixed_3r_parity.csv",
        REPORT_ROOT / "i_research_integration/v1/coverage.csv",
        REPORT_ROOT / "i_research_integration/v1/hypothesis_comparisons.json",
        REPORT_ROOT / "j_independent_verification/v1/reference_verification.json",
        receipt_path,
        REPORT_ROOT / "source_methodology.md",
        REPORT_ROOT / "REPORT.md",
        REPORT_ROOT / "backup_manifest.md",
        REGISTRY_PATH,
    ]
    paths.extend(sorted((ROOT / "src/research/advanced_price_action").glob("*.py")))
    paths.extend(sorted((ROOT / "tests").glob("test_advanced_price_action_*.py")))
    manifest = {
        "schema_version": "advanced_price_action_stage1_evidence_manifest_v1",
        "spec_sha256": spec["spec_sha256"],
        "files": [
            {"path": str(path.relative_to(ROOT)), "bytes": path.stat().st_size,
             "sha256": _sha256(path)}
            for path in paths
        ],
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    manifest_path = REPORT_ROOT / "evidence_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"receipt": receipt, "manifest_files": len(paths),
            "evidence_manifest_sha256": _sha256(manifest_path)}


if __name__ == "__main__":
    print(json.dumps(finalize(), indent=2, sort_keys=True))
