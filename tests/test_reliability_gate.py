"""Focused tests for the fail-closed research reliability gate."""

from __future__ import annotations

import copy

import pytest

from src.research.reliability_gate import (
    STATUS_EVAL_READY,
    STATUS_NOT_READY,
    STATUS_PAPER_ONLY,
    ReliabilityThresholds,
    evaluate_reliability,
)


AS_OF = "2025-03-20"


def _evaluate(evidence: dict, **kwargs) -> dict:
    return evaluate_reliability(evidence, as_of=AS_OF, **kwargs)


def _complete_evidence() -> dict:
    return {
        "partitions": {
            "development": {
                "start_date": "2023-01-01",
                "end_date": "2023-06-30",
                "start_bar_index": 0,
                "end_bar_index": 99,
                "data_sha256": "1" * 64,
                "sample_size": 90,
                "net_expectancy_r": 0.24,
                "expectancy_ci95": [0.08, 0.40],
            },
            "validation": {
                "start_date": "2023-07-10",
                "end_date": "2023-12-31",
                "start_bar_index": 105,
                "end_bar_index": 164,
                "data_sha256": "2" * 64,
                "sample_size": 60,
                "net_expectancy_r": 0.18,
                "expectancy_ci95": [0.04, 0.32],
            },
            "holdout": {
                "start_date": "2024-01-10",
                "end_date": "2024-06-30",
                "start_bar_index": 170,
                "end_bar_index": 214,
                "data_sha256": "3" * 64,
                "sample_size": 45,
                "net_expectancy_r": 0.14,
                "expectancy_ci95": [0.02, 0.27],
            },
        },
        "costs": {
            "modeled": True,
            "slippage_stress_tested": True,
            "stress_slippage_bps_per_side": 30,
            "stress_net_expectancy_r": 0.07,
            "short_costs_complete": True,
        },
        "methodology": {
            "chronological_split": True,
            "no_future_leakage": True,
            "rules_frozen_before_holdout": True,
            "independent_holdout": True,
            "experiment_id": "experiment-001",
            "strategy_version": "strategy-v1",
            "split_manifest_sha256": "4" * 64,
            "preregistered_at": "2023-07-01",
            "purge_bars": 5,
            "max_label_horizon_bars": 5,
            "shadow_validation_policy_version": "shadow-policy-v1",
            "shadow_validation_manifest_sha256": "5" * 64,
            "shadow_validation_preregistered_at": "2024-07-01",
            "shadow_degradation_tolerance_pct": 25.0,
        },
        "regimes": {
            "results": [
                {"regime": "bull", "sample_size": 35, "net_expectancy_r": 0.25},
                {"regime": "bear", "sample_size": 24, "net_expectancy_r": 0.06},
                {"regime": "sideways", "sample_size": 29, "net_expectancy_r": 0.10},
                {"regime": "high_volatility", "sample_size": 21, "net_expectancy_r": 0.04},
            ]
        },
        "risk": {"max_drawdown_pct": 11.5},
        "stability": {
            "score": 0.82,
            "positive_windows": 8,
            "total_windows": 10,
            "max_degradation_pct": 18.0,
        },
        "shadow_trading": {
            "start_date": "2024-08-01",
            "end_date": "2024-11-01",
            "calendar_days": 92,
            "trading_sessions": 65,
            "observation_count": 55,
            "net_expectancy_r": 0.11,
            "max_drawdown_pct": 8.0,
            "operational_completeness": 0.98,
            "profit_factor": 1.35,
            "calibration_passed": True,
            "prospective": True,
            "immutable_ledger": True,
            "decisions_timestamped_before_entry": True,
            "strategy_frozen": True,
            "strategy_version": "strategy-v1",
            "ledger_sha256": "b" * 64,
            "override_count": 0,
        },
        "paper_trading": {
            "start_date": "2024-11-02",
            "end_date": "2025-03-15",
            "calendar_days": 133,
            "trading_sessions": 95,
            "trade_count": 80,
            "net_expectancy_r": 0.11,
            "max_drawdown_pct": 7.0,
            "prospective": True,
            "immutable_ledger": True,
            "decisions_timestamped_before_entry": True,
            "strategy_frozen": True,
            "strategy_version": "strategy-v1",
            "ledger_sha256": "a" * 64,
            "override_count": 0,
            "profit_factor": 1.4,
            "risk_breach_count": 0,
            "ledger_agreement": 0.98,
            "max_pnl_concentration_pct": 32.0,
            "independent_reviewer_approved": True,
            "kill_switch_rehearsal_passed": True,
            "outage_procedure_passed": True,
        },
    }


def test_complete_packet_is_eval_ready_but_never_authorized() -> None:
    result = _evaluate(_complete_evidence())

    assert result["status"] == STATUS_EVAL_READY
    assert result["failed_gates"] == []
    assert result["requires_human_approval"] is True
    assert result["human_approval_recorded"] is False
    assert result["evaluation_account_authorized"] is False
    assert result["live_trading_authorized"] is False
    assert result["research_only"] is True
    assert result["certainty_possible"] is False
    assert "does not authorize" in result["disclaimer"]


def test_good_backtest_with_short_paper_record_is_paper_only() -> None:
    evidence = _complete_evidence()
    evidence["paper_trading"].update(
        {
            "start_date": "2025-02-22",
            "end_date": "2025-03-15",
            "calendar_days": 21,
            "trading_sessions": 14,
            "trade_count": 12,
        }
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "paper_calendar_days" in result["failed_gates"]
    assert "paper_trading_sessions" in result["failed_gates"]
    assert "paper_trade_count" in result["failed_gates"]
    assert all(result["gates"][key]["phase"] == "paper" for key in result["failed_gates"])
    assert result["live_trading_authorized"] is False


def test_holdout_interval_crossing_zero_fails_closed() -> None:
    evidence = _complete_evidence()
    evidence["partitions"]["holdout"]["expectancy_ci95"] = [-0.03, 0.22]

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "holdout_confidence_interval" in result["failed_gates"]
    assert "crosses zero" in result["gates"]["holdout_confidence_interval"]["reason"]


@pytest.mark.parametrize(
    ("mutator", "failed_gate"),
    [
        (
            lambda packet: packet["costs"].update({"stress_net_expectancy_r": -0.01}),
            "cost_and_slippage_stress",
        ),
        (
            lambda packet: packet["regimes"]["results"][1].update({"sample_size": 4}),
            "regime_bear",
        ),
        (
            lambda packet: packet["risk"].update({"max_drawdown_pct": 28.0}),
            "max_drawdown",
        ),
        (
            lambda packet: packet["stability"].update({"max_degradation_pct": 48.0}),
            "out_of_sample_stability",
        ),
        (
            lambda packet: packet["methodology"].update({"independent_holdout": False}),
            "methodology_integrity",
        ),
    ],
)
def test_material_reliability_failure_is_not_ready(mutator, failed_gate: str) -> None:
    evidence = _complete_evidence()
    mutator(evidence)

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert failed_gate in result["failed_gates"]


def test_missing_evidence_fails_closed_without_mutating_input() -> None:
    evidence = {"partitions": {"development": {"sample_size": 100}}}
    original = copy.deepcopy(evidence)

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert result["failed_gates"]
    assert result["live_trading_authorized"] is False
    assert evidence == original


def test_native_validation_window_and_cost_sensitivity_aliases_are_supported() -> None:
    evidence = _complete_evidence()
    evidence["windows"] = evidence.pop("partitions")
    evidence.pop("costs")
    evidence["cost_sensitivity"] = [
        {"cost_bps_per_side": 0.0, "expectancy_r": 0.16},
        {"cost_bps_per_side": 10.0, "expectancy_r": 0.12},
        {"cost_bps_per_side": 30.0, "expectancy_r": 0.07},
    ]
    evidence["checks"] = {"short_costs_complete": True}

    result = _evaluate(evidence)

    assert result["status"] == STATUS_EVAL_READY
    assert result["gates"]["cost_and_slippage_stress"]["passed"] is True
    assert result["normalised_evidence"]["costs"]["stress_slippage_bps_per_side"] == 30.0


@pytest.mark.parametrize(
    "mutation",
    [
        lambda costs: costs.pop("short_costs_complete"),
        lambda costs: costs.update({"short_costs_complete": False}),
        lambda costs: costs.update({"short_costs_complete": "true"}),
    ],
)
def test_short_cost_completeness_fails_closed(mutation) -> None:
    evidence = _complete_evidence()
    mutation(evidence["costs"])

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "short_cost_completeness" in result["failed_gates"]
    assert result["evaluation_account_authorized"] is False
    assert result["live_trading_authorized"] is False


def test_adverse_regime_without_preregistered_exclusion_is_not_ready() -> None:
    evidence = _complete_evidence()
    evidence["regimes"]["results"][1]["net_expectancy_r"] = -0.03

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert result["gates"]["regime_bear"]["passed"] is False
    assert any("bear regime expectancy is not positive" in warning for warning in result["warnings"])


def test_adverse_regime_can_pass_only_with_verified_preregistered_abstention() -> None:
    evidence = _complete_evidence()
    bear = evidence["regimes"]["results"][1]
    bear.update(
        {
            "net_expectancy_r": -0.03,
            "preregistered_exclusion": True,
            "no_exposure_verified": True,
            "actual_trade_count": 0,
            "exclusion_manifest_sha256": "d" * 64,
            "exclusion_policy_version": "exclusions-v1",
            "exclusion_preregistered_at": "2023-07-01",
            "strategy_version": "strategy-v1",
        }
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_EVAL_READY
    assert result["gates"]["regime_bear"]["passed"] is True


def test_threshold_policy_validates_unsafe_configuration() -> None:
    with pytest.raises(ValueError, match="required_regimes"):
        ReliabilityThresholds(required_regimes=())
    with pytest.raises(ValueError, match="confidence_level"):
        ReliabilityThresholds(confidence_level=1.1)
    with pytest.raises(ValueError, match="below zero"):
        ReliabilityThresholds(min_ci_lower_bound_r=-0.01)
    with pytest.raises(ValueError, match="unique"):
        ReliabilityThresholds(required_regimes=("bull", "BULL"))
    with pytest.raises(ValueError, match="canonical floor"):
        ReliabilityThresholds(development_samples=1)
    with pytest.raises(ValueError, match="canonical ceiling"):
        ReliabilityThresholds(max_drawdown_pct=100)


@pytest.mark.parametrize(
    "interval",
    [
        {"lower": 0.02, "upper": 0.20, "confidence_level": 2.0},
        {"lower": 0.50, "upper": 0.60, "confidence_level": 0.95},
        {"lower": 0.10, "upper": 0.10, "confidence_level": 0.95},
    ],
)
def test_malformed_positive_confidence_interval_fails_closed(interval: dict) -> None:
    evidence = _complete_evidence()
    evidence["partitions"]["holdout"].pop("expectancy_ci95")
    evidence["partitions"]["holdout"]["confidence_interval"] = interval

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "holdout_confidence_interval" in result["failed_gates"]


@pytest.mark.parametrize(
    "stability",
    [
        {"score": 250, "positive_windows": 8, "total_windows": 10},
        {"score": 0.8, "positive_windows": 100, "total_windows": 1},
        {"score": 0.8, "positive_windows": 2, "total_windows": 2},
    ],
)
def test_impossible_or_too_small_stability_packet_fails_closed(stability: dict) -> None:
    evidence = _complete_evidence()
    stability["max_degradation_pct"] = 10
    evidence["stability"] = stability

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert any(key.startswith("stability") or key == "positive_window_ratio" for key in result["failed_gates"])


def test_worst_available_drawdown_is_used() -> None:
    evidence = _complete_evidence()
    evidence["risk"]["max_drawdown_pct"] = 5
    evidence["partitions"]["holdout"]["closed_trade_drawdown_pct"] = -95

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert result["normalised_evidence"]["max_drawdown_pct"] == 95
    assert "max_drawdown" in result["failed_gates"]


def test_retrospective_or_mutable_paper_numbers_cannot_pass() -> None:
    evidence = _complete_evidence()
    for key in (
        "prospective",
        "immutable_ledger",
        "decisions_timestamped_before_entry",
        "strategy_frozen",
        "ledger_sha256",
    ):
        evidence["paper_trading"].pop(key)

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "paper_integrity" in result["failed_gates"]
    assert result["evaluation_account_authorized"] is False


@pytest.mark.parametrize(
    "mutator",
    [
        lambda packet: packet["partitions"]["validation"].update(
            {"start_date": "2023-06-01"}
        ),
        lambda packet: packet["partitions"]["validation"].update(
            {"data_sha256": packet["partitions"]["development"]["data_sha256"]}
        ),
    ],
)
def test_overlapping_or_reused_partition_evidence_is_not_ready(mutator) -> None:
    evidence = _complete_evidence()
    mutator(evidence)

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "methodology_integrity" in result["failed_gates"]


def test_future_historical_partition_is_not_ready() -> None:
    evidence = _complete_evidence()
    evidence["partitions"]["holdout"].update(
        {"start_date": "2097-01-01", "end_date": "2098-01-01"}
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "methodology_integrity" in result["failed_gates"]


def test_declared_purge_must_match_partition_bar_gaps() -> None:
    evidence = _complete_evidence()
    evidence["methodology"]["purge_bars"] = 1
    evidence["partitions"]["validation"]["start_bar_index"] = 101

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert result["gates"]["methodology_integrity"]["observed"]["purge_bar_gaps_verified"] is False


def test_future_dated_paper_record_is_paper_only() -> None:
    evidence = _complete_evidence()
    evidence["paper_trading"].update(
        {
            "start_date": "2098-11-02",
            "end_date": "2099-03-15",
            "calendar_days": 133,
        }
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "paper_integrity" in result["failed_gates"]
    assert result["gates"]["paper_integrity"]["observed"]["staleness_days"] is None


def test_duplicate_regime_rows_fail_instead_of_overwriting_adverse_evidence() -> None:
    evidence = _complete_evidence()
    evidence["regimes"]["results"].append(
        {"regime": "BEAR", "sample_size": 100, "net_expectancy_r": -100.0}
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_NOT_READY
    assert "regime_unique_labels" in result["failed_gates"]
    assert result["normalised_evidence"]["duplicate_regimes"] == ["bear"]


def test_shadow_and_paper_are_separate_required_stages() -> None:
    evidence = _complete_evidence()
    evidence.pop("shadow_trading")

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "shadow_integrity" in result["failed_gates"]
    assert "shadow_trading_sessions" in result["failed_gates"]


def test_shadow_must_start_after_holdout() -> None:
    evidence = _complete_evidence()
    evidence["shadow_trading"].update(
        {"start_date": "2024-06-01", "calendar_days": 153}
    )

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "shadow_integrity" in result["failed_gates"]


def test_shadow_and_paper_cannot_reuse_same_ledger_hash() -> None:
    evidence = _complete_evidence()
    evidence["paper_trading"]["ledger_sha256"] = evidence["shadow_trading"][
        "ledger_sha256"
    ]

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert "paper_integrity" in result["failed_gates"]
    assert result["gates"]["paper_integrity"]["observed"]["stage_ledgers_distinct"] is False


@pytest.mark.parametrize(
    ("field", "value", "failed_gate"),
    [
        ("profit_factor", 1.1, "shadow_profit_factor"),
        ("net_expectancy_r", 0.000001, "shadow_holdout_degradation"),
        ("calibration_passed", False, "shadow_calibration"),
    ],
)
def test_shadow_quality_failure_blocks_eval_ready(field: str, value, failed_gate: str) -> None:
    evidence = _complete_evidence()
    evidence["shadow_trading"][field] = value

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert failed_gate in result["failed_gates"]


@pytest.mark.parametrize(
    ("field", "value", "failed_gate"),
    [
        ("profit_factor", 1.1, "paper_profit_factor"),
        ("risk_breach_count", 1, "paper_risk_breaches"),
        ("ledger_agreement", 0.8, "paper_ledger_reconciliation"),
        ("max_pnl_concentration_pct", 55, "paper_pnl_concentration"),
        ("kill_switch_rehearsal_passed", False, "paper_operational_drills"),
    ],
)
def test_paper_protocol_failure_blocks_eval_ready(field: str, value, failed_gate: str) -> None:
    evidence = _complete_evidence()
    evidence["paper_trading"][field] = value

    result = _evaluate(evidence)

    assert result["status"] == STATUS_PAPER_ONLY
    assert failed_gate in result["failed_gates"]


def test_as_of_is_explicit_and_validated() -> None:
    with pytest.raises(TypeError):
        evaluate_reliability(_complete_evidence())  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="as_of"):
        evaluate_reliability(_complete_evidence(), as_of="not-a-date")


def test_non_mapping_packet_is_rejected() -> None:
    with pytest.raises(TypeError, match="mapping"):
        evaluate_reliability([], as_of=AS_OF)  # type: ignore[arg-type]
