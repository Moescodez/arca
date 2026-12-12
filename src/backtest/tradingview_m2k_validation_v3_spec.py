"""Outcome-blind supersession of the M2K Route-B validation executable.

Version 2 correctly froze the partition and admission policy, but its bound
development Pine file could not enforce the subsequently identified 2026
roll-transition and incomplete-session exclusions.  No validation outcome was
accessed.  Version 3 binds an otherwise equivalent Pine executable containing
the exact frozen, metadata-only exclusion dates.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.backtest.tradingview_m2k_validation_v2_spec import build_plan as build_v2_plan
from src.research.experiment_registry import (
    record_spec_experiment_outcome,
    register_experiment,
)


FROZEN_AT = "2026-10-26T06:44:03+00:00"
V2_CANDIDATE_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v2"
V2_PLAN_SHA256 = "f8356da84b084f0c4c37d6c94af4b825461d9aefb02974b596a4d734be97058e"
NEW_CANDIDATE_ID = "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v3"
PINE_PATH = ROOT / "tradingview/pine/thesisforge_m2k_validation_v3.pine"
EXPECTED_PINE_SHA256 = "be61f12a15ca0f314d30652aedde5fbb62713a981b67813c8496997e93f4eca5"
OUTPUT_ROOT = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1"
PLAN_PATH = OUTPUT_ROOT / "route_b_preregistration_v3.json"
V2_BLOCKED_PATH = OUTPUT_ROOT / "route_b_v2_blocked_executable_mismatch.json"
ADMISSION_PATH = OUTPUT_ROOT / "validation_data_admission.json"
QUALITY_PATH = OUTPUT_ROOT / "validation_session_quality.csv"
MANIFEST_PATH = ROOT / "data/futures/massive/m2k_validation_v2/manifest.json"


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


def build_v2_blocked_outcome() -> dict[str, Any]:
    """Describe the pre-outcome executable/admission conflict."""
    return {
        "schema_version": "m2k_validation_v2_blocked_v1",
        "classification": "BLOCKED",
        "reason": "EXECUTABLE_CANNOT_ENFORCE_FROZEN_ADMISSION_EXCLUSIONS",
        "detail": (
            "The v2 plan bound the development Pine executable, whose admittedDate predicate "
            "does not exclude the outcome-blind 2026 roll-transition and incomplete-data "
            "sessions. A full native replay could therefore alter later account and risk state."
        ),
        "affected_sessions": {
            "incomplete_rth": ["2026-03-06", "2026-03-16"],
            "causal_roll_transition": ["2026-03-17", "2026-06-16"],
        },
        "validation_performance_accessed": False,
        "final_holdout_accessed": False,
        "broker_execution_enabled": False,
    }


def build_plan() -> dict[str, Any]:
    pine_sha256 = _file_sha256(PINE_PATH)
    if pine_sha256 != EXPECTED_PINE_SHA256:
        raise RuntimeError(f"Pine source changed: {pine_sha256}")
    base = build_v2_plan()
    if base["plan_sha256"] != V2_PLAN_SHA256:
        raise RuntimeError("v2 plan digest changed")
    plan = copy.deepcopy({key: value for key, value in base.items() if key != "plan_sha256"})
    plan.update({
        "schema_version": "m2k_independent_validation_preregistration_v3",
        "candidate_id": NEW_CANDIDATE_ID,
        "frozen_at": FROZEN_AT,
        "route": "B_NEW_PREREGISTRATION_V3_EXECUTABLE_ADMISSION_REPAIR",
        "supersedes_candidate_id": V2_CANDIDATE_ID,
        "supersedes_plan_sha256": V2_PLAN_SHA256,
        "supersession_reason": (
            "Before any validation outcome was accessed, v2 was found unable to enforce its "
            "frozen metadata-only session exclusions in TradingView. V3 changes only executable "
            "identity, validation defaults, and those exact exclusions."
        ),
    })
    plan["executable"].update({
        "path": str(PINE_PATH.relative_to(ROOT)),
        "sha256": pine_sha256,
        "equivalence_to_development_logic": (
            "Entry, order timing, stop, target, sizing, risk cap, session-loss state, costs, "
            "and forced-exit logic are unchanged. Defaults bind fixed q2 and the frozen validation "
            "dates; admittedDate binds the metadata-only excluded sessions."
        ),
    })
    plan["executable"]["required_inputs"].update({
        "validation_start": "2026-01-05",
        "validation_end": "2026-06-30",
    })
    plan["causal_data_admission"].update({
        "frozen_cash_closed_sessions": [
            "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19"
        ],
        "frozen_incomplete_rth_sessions": ["2026-03-06", "2026-03-16"],
        "frozen_causal_roll_transition_sessions": ["2026-03-17", "2026-06-16"],
        "admission_receipt": str(ADMISSION_PATH.relative_to(ROOT)),
        "admission_receipt_sha256": _file_sha256(ADMISSION_PATH),
        "session_quality_receipt": str(QUALITY_PATH.relative_to(ROOT)),
        "session_quality_receipt_sha256": _file_sha256(QUALITY_PATH),
        "validation_manifest": str(MANIFEST_PATH.relative_to(ROOT)),
        "validation_manifest_sha256": _file_sha256(MANIFEST_PATH),
        "admitted_sessions": 118,
        "excluded_sessions": 9,
    })
    plan["partitions"]["validation_or_holdout_outcomes_seen_before_freeze"] = False
    plan["validation_execution_authorized"] = True
    plan["validation_execution_count_allowed"] = 1
    plan["final_holdout"]["access_authorized_by_this_plan"] = False
    plan["broker_execution_enabled"] = False
    plan["plan_sha256"] = _digest(plan)
    return plan


def freeze_protocol() -> dict[str, Any]:
    """Record v2's fail-closed disposition and preregister v3 idempotently."""
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    blocked = build_v2_blocked_outcome()
    V2_BLOCKED_PATH.write_text(
        json.dumps(blocked, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    v2_outcome_recorded = record_spec_experiment_outcome(
        strategy_id=V2_CANDIDATE_ID,
        spec_sha256=V2_PLAN_SHA256,
        outcome=blocked,
        status="BLOCKED_EXECUTABLE_ADMISSION_MISMATCH",
        source=str(V2_BLOCKED_PATH.relative_to(ROOT)),
        recorded_at=FROZEN_AT,
    )
    plan = build_plan()
    PLAN_PATH.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    registered = register_experiment(
        hypothesis=plan["hypothesis"],
        strategy_id=plan["candidate_id"],
        spec_sha256=plan["plan_sha256"],
        parameters=plan,
        instrument="M2K",
        timeframe="1min",
        partition=(
            "independent_validation_2026-01-05_2026-06-30; "
            "final_holdout_2026-07-01_2026-10-23_sealed"
        ),
        status="PREREGISTERED_INDEPENDENT_VALIDATION_V3_PENDING",
        timestamp=FROZEN_AT,
        outcome=None,
        source=str(PLAN_PATH.relative_to(ROOT)),
    )
    return {
        "candidate_id": plan["candidate_id"],
        "plan_sha256": plan["plan_sha256"],
        "pine_sha256": plan["executable"]["sha256"],
        "v2_outcome_recorded": v2_outcome_recorded,
        "v3_registered": registered,
        "validation": plan["partitions"]["independent_validation"],
        "final_holdout": plan["partitions"]["final_holdout_sealed"],
        "performance_accessed": False,
    }


if __name__ == "__main__":
    print(json.dumps(freeze_protocol(), indent=2, sort_keys=True))
