from __future__ import annotations

import hashlib
import json

import pandas as pd
import pytest

from src.backtest.tradingview_m2k_validation_v2_data import _scheduled_close_for_session
from src.backtest.tradingview_m2k_validation_v2_spec import (
    COVERAGE_RECEIPT,
    EXPECTED_PINE_SHA256,
    OLD_PLAN_SHA256,
    PINE_PATH,
    build_plan,
    build_provenance,
)


needs_receipt = pytest.mark.skipif(
    not COVERAGE_RECEIPT.exists(),
    reason="coverage_probe_receipt.json not present (reports/ is gitignored)",
)


def _canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@needs_receipt
def test_route_b_plan_is_self_hashing_and_executable_bound() -> None:
    plan = build_plan()
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    assert plan["plan_sha256"] == _canonical_digest(unsigned)
    assert hashlib.sha256(PINE_PATH.read_bytes()).hexdigest() == EXPECTED_PINE_SHA256
    assert plan["executable"]["sha256"] == EXPECTED_PINE_SHA256
    assert plan["preserved_original_plan_sha256"] == OLD_PLAN_SHA256
    assert plan["broker_execution_enabled"] is False


@needs_receipt
def test_partitions_are_exact_chronological_and_holdout_is_sealed() -> None:
    plan = build_plan()
    partitions = plan["partitions"]
    assert partitions["development_preserved"] == ["2025-03-17", "2026-01-02"]
    assert partitions["independent_validation"] == ["2026-01-05", "2026-06-30"]
    assert partitions["final_holdout_sealed"] == ["2026-07-01", "2026-10-23"]
    assert partitions["development_preserved"][1] < partitions["independent_validation"][0]
    assert partitions["independent_validation"][1] < partitions["final_holdout_sealed"][0]
    assert plan["final_holdout"]["access_authorized_by_this_plan"] is False
    assert partitions["validation_or_holdout_outcomes_seen_before_freeze"] is False


@needs_receipt
def test_admission_and_decision_rules_fail_closed() -> None:
    plan = build_plan()
    admission = plan["causal_data_admission"]
    assert admission["required_rth_minutes"] == 390
    assert admission["missing_price_imputation"] == "forbidden"
    assert admission["minimum_admitted_validation_sessions"] == 100
    assert admission["admission_failure_disposition"] == "BLOCKED"
    assert "prior completed RTH volume" in admission["roll_policy"]
    assert plan["decision_rule"]["minimum_completed_trades_for_pass"] == 100
    assert plan["independent_verification"]["mismatch_disposition"] == "BLOCKED"
    assert [
        row["total_adverse_slippage_ticks_per_side"]
        for row in plan["execution_scenarios"]
    ] == [1, 2, 3]


def test_provenance_supports_route_b_without_claiming_original_recovery() -> None:
    provenance = build_provenance()
    assert provenance["partition_recovery_result"] == "NOT_RECOVERED"
    assert provenance["selected_route"] == "B_NEW_PREREGISTRATION"
    assert provenance["strategy_performance_accessed_during_recovery"] is False
    assert provenance["registry_evidence"]["registrations_with_m2k_validation_dates"] == 0
    assert provenance["registry_evidence"]["registrations_with_m2k_holdout_dates"] == 0
    assert provenance["executable_evidence"]["equivalence_status"] == (
        "CHRONOLOGICALLY_SUPPORTED_NOT_CRYPTOGRAPHICALLY_PROVEN"
    )


@needs_receipt
def test_coverage_receipt_contains_metadata_only() -> None:
    receipt = json.loads(COVERAGE_RECEIPT.read_text(encoding="utf-8"))
    assert receipt["estimated_incremental_cost_usd"] == 0
    assert all(row["returned_bars"] == 1 for row in receipt["probes"])
    assert receipt["outcome_data_policy"] == {
        "ohlc_printed": False,
        "ohlc_persisted": False,
        "returns_computed": False,
        "signals_computed": False,
        "strategy_performance_accessed": False,
    }


def test_schedule_selector_ignores_prior_holiday_events_attached_to_monday() -> None:
    schedule = pd.DataFrame({
        "session_end_date": ["2026-06-22", "2026-06-22", "2026-06-22"],
        "event": ["close", "close", "close"],
        "timestamp": pd.to_datetime([
            "2026-06-19T17:00:00+00:00",
            "2026-06-20T22:00:00+00:00",
            "2026-06-22T21:00:00+00:00",
        ], utc=True),
    })
    assert _scheduled_close_for_session(schedule, "2026-06-22") == pd.Timestamp(
        "2026-06-22 17:00:00", tz="America/New_York"
    )
