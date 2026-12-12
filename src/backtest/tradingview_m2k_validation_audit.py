"""Fail-closed preflight for the one-time frozen M2K validation.

This module intentionally does not open TradingView, read validation trades, or
calculate validation performance.  It verifies whether the frozen plan is
specific enough to identify the untouched validation population before any
outcome can be observed.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.backtest.tradingview_m2k_sizing_spec import build_specs
from src.research.experiment_registry import read_registry, record_experiment_outcome


PLAN_PATH = ROOT / "reports/futures/tradingview_m2k_sizing/validation_candidate_preregistration.json"
PINE_PATH = ROOT / "tradingview/pine/thesisforge_m2k_sizing_v1.pine"
OUTPUT_ROOT = ROOT / "reports/futures/tradingview_m2k_validation"
EXPECTED_PLAN_SHA256 = "6e0ed54cf5bf283ac66ab18d8b35c8c6566180e1c9684dd73192eb6502d4c903"


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit(*, register_blocked_attempt: bool = True) -> dict[str, Any]:
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    computed_plan_sha256 = _digest(unsigned)
    source = next(
        row for row in build_specs()
        if row["strategy_id"] == plan["source_development_strategy_id"]
    )
    registry = read_registry()
    registrations = [
        row for row in registry
        if row.get("event_type") == "experiment_registration"
        and row.get("strategy_id") == plan["candidate_id"]
        and row.get("spec_sha256") == plan["plan_sha256"]
    ]

    validation_date_fields = {
        key: plan.get(key) for key in (
            "validation_dates", "validation_start", "validation_end",
            "validation_period", "validation_sessions",
        ) if plan.get(key) is not None
    }
    holdout_date_fields = {
        key: plan.get(key) for key in (
            "holdout_dates", "holdout_start", "holdout_end", "final_holdout_dates",
        ) if plan.get(key) is not None
    }
    thresholds = plan.get("validation_decision_rule", {}).get("required", [])
    slippage = [plan.get("base_total_slippage_ticks_per_side")] + list(
        plan.get("stress_total_slippage_ticks_per_side", [])
    )
    excluded_dates = plan.get("holiday_and_roll_exclusions", [])
    pine_sha256 = _file_sha256(PINE_PATH)

    blockers = []
    if not validation_date_fields:
        blockers.append({
            "code": "VALIDATION_BOUNDARIES_UNDEFINED",
            "materiality": "CRITICAL",
            "detail": (
                "The plan says one_time_validation_only but contains no validation start, end, "
                "session list, or deterministic rule that selects the validation period."
            ),
        })
    if not holdout_date_fields:
        blockers.append({
            "code": "FINAL_HOLDOUT_BOUNDARY_UNDEFINED",
            "materiality": "CRITICAL",
            "detail": (
                "The final holdout is named as sealed but its start/end or session membership is not bound, "
                "so a validation query cannot prove it avoids the holdout."
            ),
        })
    if not plan.get("validation_admission_policy"):
        blockers.append({
            "code": "VALIDATION_ADMISSION_RULE_UNDEFINED",
            "materiality": "CRITICAL",
            "detail": (
                "The plan stores a finite list of development-era roll/holiday exclusions, but no rule for "
                "missing RTH bars, validation-period rolls, early closes, or cash-closed sessions."
            ),
        })
    if not plan.get("pine_source_sha256"):
        blockers.append({
            "code": "EXECUTABLE_PINE_NOT_HASH_BOUND",
            "materiality": "CRITICAL",
            "detail": (
                "The plan binds parameter/spec hashes but not the Pine source bytes. The current local source "
                f"hash is {pine_sha256}, which cannot be proven to be the frozen TradingView executable."
            ),
        })
    if not plan.get("protective_stop_rule"):
        blockers.append({
            "code": "PROTECTIVE_STOP_RULE_NOT_SELF_CONTAINED",
            "materiality": "HIGH",
            "detail": (
                "The plan says original protective stop/risk policy indirectly but does not state the stop "
                "calculation; the source development spec contains risk caps, not the complete stop algorithm."
            ),
        })

    checks = {
        "plan_file_sha256": _file_sha256(PLAN_PATH),
        "declared_plan_sha256": plan.get("plan_sha256"),
        "computed_plan_sha256": computed_plan_sha256,
        "plan_hash_matches": computed_plan_sha256 == plan.get("plan_sha256") == EXPECTED_PLAN_SHA256,
        "source_development_spec_declared": plan.get("source_development_spec_sha256"),
        "source_development_spec_computed": source["spec_sha256"],
        "source_development_spec_matches": source["spec_sha256"] == plan.get("source_development_spec_sha256"),
        "registry_registration_count": len(registrations),
        "registry_registration_unique": len(registrations) == 1,
        "strategy_parameters": {
            "symbol": plan.get("symbol"), "opening_range_et": plan.get("opening_range_et"),
            "entry_timeframe_minutes": plan.get("entry_timeframe_minutes"),
            "entry_method": plan.get("entry_method"), "fixed_quantity": plan.get("fixed_quantity"),
            "target_r": plan.get("target_r"), "maximum_initial_risk_usd": plan.get("maximum_initial_risk_usd"),
            "session_loss_limit_usd": plan.get("session_loss_limit_usd"),
            "entry_cutoff_et": plan.get("entry_cutoff_et"), "forced_flat_et": plan.get("forced_flat_et"),
            "round_turn_cost_usd_per_contract": plan.get("round_turn_cost_usd_per_contract"),
        },
        "slippage_ticks_per_side": slippage,
        "slippage_tiers_complete": slippage == [1, 2, 3],
        "economic_success_thresholds": thresholds,
        "economic_thresholds_present": bool(thresholds),
        "validation_date_fields": validation_date_fields,
        "holdout_date_fields": holdout_date_fields,
        "finite_exclusion_dates": excluded_dates,
        "current_pine_sha256_unbound": pine_sha256,
    }
    performance_accessed = False
    classification = "BLOCKED" if blockers else "READY_TO_OPEN_VALIDATION"
    result = {
        "schema_version": "tradingview_m2k_validation_preflight_v1",
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "candidate_id": plan["candidate_id"], "plan_sha256": plan["plan_sha256"],
        "classification": classification, "checks": checks, "blockers": blockers,
        "validation_performance_accessed": performance_accessed,
        "tradingview_opened_for_validation": False,
        "native_validation_exports_created": False,
        "final_holdout_accessed": False,
        "broker_execution_enabled": False,
        "remediation_boundary": (
            "A new prospective amendment may define dates, holdout boundary, causal admission rules, "
            "protective-stop text, and the Pine source hash before any validation performance is viewed. "
            "The existing frozen plan must remain unchanged and the amendment must receive its own hash."
        ),
    }
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_ROOT / "preflight_audit.json"
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if register_blocked_attempt and blockers:
        record_experiment_outcome(
            strategy_id=plan["candidate_id"], plan_sha256=plan["plan_sha256"],
            outcome={
                "classification": "BLOCKED", "blocker_codes": [row["code"] for row in blockers],
                "validation_performance_accessed": False, "final_holdout_accessed": False,
                "broker_execution_enabled": False,
            },
            status="VALIDATION_BLOCKED_PROTOCOL_INCOMPLETE",
            source=str(output.relative_to(ROOT)), recorded_at=result["audited_at"],
        )
    return result


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2, sort_keys=True))
