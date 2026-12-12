"""Fail-closed tests for validation-lab edge promotion and report readiness."""

from __future__ import annotations

import copy
import json
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from src.backtest.validation_lab.common import (
    RESEARCH_BOARD_SCHEMA_VERSION,
    STRATEGY_CONTRACT_ID,
    WALK_FORWARD_SCHEMA_VERSION,
    canonical_payload_sha256,
    edge_label,
    validate_walk_forward_receipt,
    validation_strategy_identity_hash,
    validation_subject_hash,
)
from src.backtest.validation_lab.edge_discovery import run_edge_discovery
from src.backtest.validation_lab.lab_report import build_validation_lab_report


def _costed_backtest(
    n: int = 36,
    *,
    gross: float = 2.0,
    net: float = 1.0,
    confidence: object = 70,
) -> dict:
    first = date(2025, 1, 1)
    samples = []
    for index in range(n):
        samples.append(
            {
                "ticker": ("AMD", "QQQ", "SPY")[index % 3],
                "entry_date": (first + timedelta(days=index)).isoformat(),
                "research_classification": "Watchlist Research Candidate",
                "setup_label": "A",
                "risk_status": "OK",
                "backtest_edge_label": "DEPENDABLE",
                "market_regime": "bullish",
                "volatility_regime": "low_volatility",
                "pattern": "Breakout",
                "return_5d": gross,
                "net_return_estimate": net,
                "cost_model_used": "stock_etf_friction_v1",
                "cost_confidence": "medium",
            }
        )
    config = {
        "tickers": ["AMD", "QQQ", "SPY"],
        "horizons": [5],
        "timeframes": ["1d"],
        "period": "5y",
        "skip_news": True,
        "step_bars": 5,
        "fast": False,
    }
    payload = {
        "schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "strategy_identity_hash": validation_strategy_identity_hash(),
        "validation_subject_hash": validation_subject_hash(config),
        "generated_at": "2026-10-19T10:00:00Z",
        "config": config,
        "primary_horizon": 5,
        "sample_count": n,
        "samples": samples,
        "source_confidence_score": confidence,
        "no_lookahead": True,
        "window_end_bounds_outcomes": True,
        "cost_model_status": "stock_etf_friction_v1 applied to samples",
    }
    try:
        payload["report_receipt_hash"] = canonical_payload_sha256(payload)
    except ValueError:
        payload["report_receipt_hash"] = "0" * 64
    return payload


def _passing_walk_forward(backtest: dict) -> dict:
    payload = {
        "schema_version": WALK_FORWARD_SCHEMA_VERSION,
        "backtest_schema_version": RESEARCH_BOARD_SCHEMA_VERSION,
        "strategy_contract_id": STRATEGY_CONTRACT_ID,
        "strategy_identity_hash": backtest["strategy_identity_hash"],
        "validation_subject_hash": backtest["validation_subject_hash"],
        "generated_at": "2026-10-19T11:00:00Z",
        "validation_status": "complete",
        "validation_performance": 0.55,
        "out_of_sample_performance": 0.42,
        "promotion_allowed": False,
        "windows": {
            "train": {
                "sample_count": 30,
                "costed_return_sample_count": 30,
                "avg_forward_return": 0.60,
                "net_return_ci95": [0.12, 0.70],
            },
            "validation": {
                "sample_count": 30,
                "costed_return_sample_count": 30,
                "avg_forward_return": 0.55,
                "net_return_ci95": [0.11, 0.80],
            },
            "out_of_sample": {
                "sample_count": 30,
                "costed_return_sample_count": 30,
                "avg_forward_return": 0.42,
                "net_return_ci95": [0.08, 0.76],
            },
        },
        "validation_gate": {
            "passed": True,
            "failure_reasons": [],
            "observed_fold_samples": {
                "train": 30,
                "validation": 30,
                "out_of_sample": 30,
            },
            "observed_total_samples": 90,
            "minimum_total_samples": 30,
            "minimum_out_of_sample_samples": 15,
            "requires_positive_costed_validation_and_oos_return": True,
            "requires_positive_validation_and_oos_ci95_lower_bound": True,
            "maximum_forward_horizon_bars": 5,
            "effective_sample_step_bars": 5,
            "forward_labels_non_overlapping": True,
        },
    }
    payload["receipt_hash"] = canonical_payload_sha256(payload)
    return payload


def test_edge_label_never_validates_small_negative_or_unverified_samples() -> None:
    assert (
        edge_label(20, net_expectancy=2.0, validation_evidence_passed=True)
        == "developing edge"
    )
    assert (
        edge_label(35, net_expectancy=-0.01, validation_evidence_passed=True)
        == "candidate edge"
    )
    assert (
        edge_label(35, net_expectancy=1.0, validation_evidence_passed=False)
        == "candidate edge"
    )
    assert (
        edge_label(35, net_expectancy=1.0, validation_evidence_passed=True)
        == "validated edge"
    )


def test_validation_subject_hash_excludes_fold_controls_but_binds_cohort() -> None:
    base = {
        "tickers": ["qqq", "AMD"],
        "horizons": [5, 1],
        "timeframes": ["1D"],
        "period": "5Y",
        "skip_news": True,
        "start": "2024-01-01",
        "end": "2024-06-30",
        "max_samples": 50,
        "step_bars": 5,
    }
    different_fold = {
        **base,
        "start": "2025-01-01",
        "end": "2025-06-30",
        "max_samples": 500,
        "step_bars": 60,
    }
    different_cohort = {**base, "tickers": ["SPY", "AMD"]}

    assert validation_subject_hash(base) == validation_subject_hash(different_fold)
    assert validation_subject_hash(base) != validation_subject_hash(different_cohort)
    identity = validation_strategy_identity_hash()
    assert len(identity) == 64
    assert int(identity, 16) >= 0


def test_matching_receipt_promotes_only_positive_costed_edges() -> None:
    backtest = _costed_backtest()
    result = run_edge_discovery(
        backtest,
        walk_forward=_passing_walk_forward(backtest),
    )

    assert result["edge_validation_gate"]["passed"] is True
    assert result["walk_forward_receipt"]["receipt_hash_verified"] is True
    assert result["validated_edges"]
    for edge in result["validated_edges"]:
        assert edge["costed_sample_size"] >= 30
        assert edge["net_avg_return"] > 0
        assert edge["net_median_return"] > 0
        assert edge["net_return_ci95"][0] > 0
        assert edge["promotion_metric"] == "net_return_estimate"
        assert edge["gross_metrics_diagnostic_only"] is True


def test_positive_gross_negative_net_remains_diagnostic_only() -> None:
    backtest = _costed_backtest(gross=3.0, net=-0.25)
    result = run_edge_discovery(
        backtest,
        walk_forward=_passing_walk_forward(backtest),
    )

    assert result["validated_edges"] == []
    assert result["edge_validation_gate"]["passed"] is False
    assert result["edges_discovered"]
    assert all(edge["gross_avg_return"] > 0 for edge in result["edges_discovered"])
    assert all(edge["net_avg_return"] < 0 for edge in result["edges_discovered"])
    assert all(
        edge["edge_label"] not in ("validated edge", "robust edge")
        for edge in result["edges_discovered"]
    )


@pytest.mark.parametrize("confidence", [None, 0, float("nan"), "70"])
def test_missing_or_invalid_source_confidence_fails_closed(confidence: object) -> None:
    backtest = _costed_backtest(confidence=confidence)
    result = run_edge_discovery(
        backtest,
        walk_forward=_passing_walk_forward(backtest),
    )

    assert result["edge_validation_gate"]["passed"] is False
    assert result["validated_edges"] == []
    assert result["source_confidence"]["passed"] is False


def test_legacy_tampered_or_wrong_identity_receipts_fail_closed() -> None:
    backtest = _costed_backtest()
    valid = _passing_walk_forward(backtest)

    legacy = copy.deepcopy(valid)
    legacy.pop("schema_version")
    legacy["receipt_hash"] = canonical_payload_sha256(
        {key: value for key, value in legacy.items() if key != "receipt_hash"}
    )
    tampered = copy.deepcopy(valid)
    tampered["validation_performance"] = 99.0
    wrong_identity = copy.deepcopy(valid)
    wrong_identity["strategy_identity_hash"] = "b" * 64
    wrong_identity["receipt_hash"] = canonical_payload_sha256(
        {key: value for key, value in wrong_identity.items() if key != "receipt_hash"}
    )

    expected_reason = (
        (legacy, "walk_forward_schema_unknown_or_legacy"),
        (tampered, "walk_forward_receipt_hash_invalid"),
        (wrong_identity, "strategy_identity_mismatch"),
    )
    for receipt, reason in expected_reason:
        result = run_edge_discovery(backtest, walk_forward=receipt)
        assert result["edge_validation_gate"]["passed"] is False
        assert result["validated_edges"] == []
        assert reason in result["walk_forward_receipt"]["failure_reasons"]


def test_backtest_mutation_and_validation_subject_mismatch_fail_closed() -> None:
    backtest = _costed_backtest()
    receipt = _passing_walk_forward(backtest)

    mutated_backtest = copy.deepcopy(backtest)
    mutated_backtest["samples"][0]["net_return_estimate"] = 999.0
    mutated = run_edge_discovery(mutated_backtest, walk_forward=receipt)
    assert mutated["validated_edges"] == []
    assert "backtest_report_receipt_hash_invalid" in mutated["walk_forward_receipt"]["failure_reasons"]

    wrong_subject = copy.deepcopy(receipt)
    wrong_subject["validation_subject_hash"] = "b" * 64
    wrong_subject["receipt_hash"] = canonical_payload_sha256(
        {key: value for key, value in wrong_subject.items() if key != "receipt_hash"}
    )
    mismatched = run_edge_discovery(backtest, walk_forward=wrong_subject)
    assert mismatched["validated_edges"] == []
    assert "validation_subject_mismatch" in mismatched["walk_forward_receipt"]["failure_reasons"]


def test_duplicate_observations_do_not_satisfy_sample_floor() -> None:
    backtest = _costed_backtest(n=1)
    backtest["samples"] = backtest["samples"] * 40
    backtest["sample_count"] = 40
    backtest["report_receipt_hash"] = canonical_payload_sha256(
        {key: value for key, value in backtest.items() if key != "report_receipt_hash"}
    )
    result = run_edge_discovery(
        backtest,
        walk_forward=_passing_walk_forward(backtest),
    )

    assert result["validated_edges"] == []
    assert result["edges_discovered"]
    assert all(edge["costed_sample_size"] == 1 for edge in result["edges_discovered"])
    assert all(edge["duplicate_observation_count"] == 39 for edge in result["edges_discovered"])


def test_walk_forward_receipt_requires_positive_ci_and_nonoverlap() -> None:
    backtest = _costed_backtest()
    receipt = _passing_walk_forward(backtest)
    receipt["windows"]["out_of_sample"]["net_return_ci95"] = [-0.1, 0.7]
    receipt["validation_gate"]["effective_sample_step_bars"] = 4
    receipt["validation_gate"]["forward_labels_non_overlapping"] = False
    receipt["receipt_hash"] = canonical_payload_sha256(
        {key: value for key, value in receipt.items() if key != "receipt_hash"}
    )

    checked = validate_walk_forward_receipt(backtest, receipt)
    assert checked["valid"] is False
    assert "out_of_sample_costed_ci_invalid_or_nonpositive" in checked["failure_reasons"]
    assert "forward_labels_overlap_or_unverified" in checked["failure_reasons"]


def test_lab_report_readiness_requires_verified_bound_edges(tmp_path) -> None:
    backtest = _costed_backtest()
    valid_path = tmp_path / "walk_forward_validation_valid.json"
    valid_path.write_text(
        json.dumps(_passing_walk_forward(backtest)),
        encoding="utf-8",
    )

    auxiliary = (
        patch(
            "src.backtest.validation_lab.lab_report.run_strategy_attribution",
            return_value={},
        ),
        patch(
            "src.backtest.validation_lab.lab_report.run_failure_analysis",
            return_value={"top_causes": []},
        ),
        patch(
            "src.backtest.validation_lab.lab_report.run_rule_improvement_suggestions",
            return_value={"suggestions": []},
        ),
        patch(
            "src.backtest.validation_lab.lab_report.build_validation_dashboard",
            return_value={"overfitting_warnings": []},
        ),
    )
    with patch(
        "src.backtest.validation_lab.lab_report.load_latest_backtest",
        return_value=backtest,
    ), patch(
        "src.backtest.validation_lab.lab_report.find_latest_report",
        return_value=valid_path,
    ), auxiliary[0], auxiliary[1], auxiliary[2], auxiliary[3]:
        ready = build_validation_lab_report()

    assert ready["ready_for_serious_use"] is True
    assert ready["readiness_gate"]["passed"] is True
    assert ready["what_worked_historically"]

    legacy_path = tmp_path / "walk_forward_validation_legacy.json"
    legacy_path.write_text(json.dumps({"validation_gate": {"passed": True}}), encoding="utf-8")
    with patch(
        "src.backtest.validation_lab.lab_report.load_latest_backtest",
        return_value=backtest,
    ), patch(
        "src.backtest.validation_lab.lab_report.find_latest_report",
        return_value=legacy_path,
    ), auxiliary[0], auxiliary[1], auxiliary[2], auxiliary[3]:
        blocked = build_validation_lab_report()

    assert blocked["ready_for_serious_use"] is False
    assert blocked["readiness_gate"]["passed"] is False
    assert blocked["what_worked_historically"] == []
    assert "walk_forward_schema_unknown_or_legacy" in blocked["readiness_gate"]["failure_reasons"]
