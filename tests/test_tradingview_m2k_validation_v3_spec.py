from __future__ import annotations

import hashlib
import json

from src.backtest.tradingview_m2k_validation_v3_spec import (
    EXPECTED_PINE_SHA256,
    PINE_PATH,
    V2_PLAN_SHA256,
    build_plan,
    build_v2_blocked_outcome,
)


def _canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def test_v3_is_self_hashing_and_binds_admission_aware_executable() -> None:
    plan = build_plan()
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    assert plan["plan_sha256"] == _canonical_digest(unsigned)
    assert hashlib.sha256(PINE_PATH.read_bytes()).hexdigest() == EXPECTED_PINE_SHA256
    assert plan["executable"]["sha256"] == EXPECTED_PINE_SHA256
    assert plan["supersedes_plan_sha256"] == V2_PLAN_SHA256
    assert plan["validation_execution_count_allowed"] == 1
    assert plan["broker_execution_enabled"] is False


def test_v3_preserves_partitions_rules_and_sealed_holdout() -> None:
    plan = build_plan()
    assert plan["partitions"]["independent_validation"] == ["2026-01-05", "2026-06-30"]
    assert plan["partitions"]["final_holdout_sealed"] == ["2026-07-01", "2026-10-23"]
    assert plan["decision_rule"]["minimum_completed_trades_for_pass"] == 100
    assert [row["total_adverse_slippage_ticks_per_side"] for row in plan["execution_scenarios"]] == [1, 2, 3]
    assert plan["final_holdout"]["access_authorized_by_this_plan"] is False


def test_v3_freezes_all_metadata_only_exclusions() -> None:
    admission = build_plan()["causal_data_admission"]
    assert admission["admitted_sessions"] == 118
    assert admission["excluded_sessions"] == 9
    assert admission["frozen_incomplete_rth_sessions"] == ["2026-03-06", "2026-03-16"]
    assert admission["frozen_causal_roll_transition_sessions"] == ["2026-03-17", "2026-06-16"]


def test_v2_blocked_before_performance_access() -> None:
    blocked = build_v2_blocked_outcome()
    assert blocked["classification"] == "BLOCKED"
    assert blocked["validation_performance_accessed"] is False
    assert blocked["final_holdout_accessed"] is False
    assert blocked["broker_execution_enabled"] is False


def test_v3_pine_diff_is_limited_to_identity_defaults_and_admission() -> None:
    source = PINE_PATH.read_text(encoding="utf-8")
    assert "Confirmed breakout" in source
    assert 'input.int(2, "Fixed contracts"' in source
    assert "strategy.position_avg_price + 3.0 * riskPoints" in source
    assert "strategy.close_all(comment=\"15:55 ET flat\")" in source
    assert "2026 and m == 3 and d == 17" in source
    assert "2026 and m == 6 and d == 16" in source
