"""Tests for the research-only order-flow/ICT provenance audit."""

from __future__ import annotations

import json

import pytest

from src.research.order_flow_capability import (
    STATUS_NOT_SUPPORTED,
    STATUS_SUPPORTED_MEASUREMENT,
    STATUS_SUPPORTED_PROXY,
    audit_order_flow_capability,
    current_implementation_audit,
    feature_requirements_catalog,
    merge_feature_gate,
)


AS_OF = "2025-03-20"


def _definition(feature_id: str) -> dict:
    return {
        "definition_id": feature_id,
        "version": "v1",
        "confirmation_rule": "Evaluate only after the final required observation closes.",
        "invalidation_rule": "Invalidate when the frozen opposite condition occurs.",
        "falsification_rule": "Reject if held-out net expectancy is not positive after costs.",
        "timestamp_rule": "Features at t may use observations timestamped no later than t.",
        "frozen_before_evaluation": True,
        "definition_sha256": "d" * 64,
    }


def _daily_bar() -> dict:
    return {
        "source_name": "local OHLCV cache",
        "kind": "bar",
        "fields": ["timestamp", "open", "high", "low", "close", "volume"],
        "interval": "1d",
        "as_of": "2025-03-15",
        "data_sha256": "a" * 64,
        "timestamp_ordered": True,
    }


def _trade_stream() -> dict:
    return {
        "source_name": "licensed historical feed",
        "kind": "trade",
        "fields": ["timestamp", "price", "size", "trade_id", "conditions"],
        "as_of": "2025-03-15",
        "data_sha256": "b" * 64,
        "timestamp_ordered": True,
        "sequence_preserved": True,
        "timezone": "America/New_York",
        "session_calendar": "XNYS",
        "venue_coverage": ["CTA", "UTP"],
        "condition_policy_version": "equities-trades-v1",
    }


def _quote_stream() -> dict:
    return {
        "source_name": "licensed historical feed",
        "kind": "quote",
        "fields": [
            "timestamp",
            "bid_price",
            "ask_price",
            "bid_size",
            "ask_size",
            "conditions",
        ],
        "as_of": "2025-03-15",
        "data_sha256": "c" * 64,
        "timestamp_ordered": True,
        "sequence_preserved": True,
        "timezone": "America/New_York",
        "session_calendar": "XNYS",
        "venue_coverage": ["CTA", "UTP"],
        "condition_policy_version": "nbbo-quotes-v1",
    }


def _classifier() -> dict:
    return {
        "method": "quote test with tick-test fallback",
        "version": "v1",
        "quote_lag_policy": "latest eligible quote no more than 500 ms before trade",
        "midpoint_policy": "tick-test fallback; otherwise unclassified",
        "unclassified_trade_policy": "exclude and publish excluded share",
        "locked_before_evaluation": True,
        "validation_sample_sha256": "e" * 64,
    }


def _alignment() -> dict:
    return {
        "same_instrument": True,
        "clock_synchronized": True,
        "sequence_preserved": True,
        "join_tolerance_ms": 500,
    }


def _attestation(*, microstructure: bool = False) -> dict:
    value = {
        "manifest_sha256": "9" * 64,
        "verified_at": "2025-03-19",
        "verifier_id": "local-integrity-check-v1",
        "verification_method": "Recomputed declared SHA-256 values and validated schemas.",
        "dataset_hashes_recomputed": True,
        "schema_validated": True,
        "timestamp_order_validated": True,
        "no_future_records_validated": True,
        "definition_hashes_recomputed": True,
    }
    if microstructure:
        value.update(
            {
                "provider_entitlements_confirmed": True,
                "venue_coverage_reviewed": True,
                "fallback_rows_excluded": True,
            }
        )
    return value


def test_current_inventory_does_not_claim_true_order_flow() -> None:
    inventory = current_implementation_audit()

    assert inventory["implemented"]["daily_aggregate_bars"] is True
    assert inventory["implemented"]["point_in_time_quote_snapshot_client"] is True
    assert inventory["implemented"]["historical_trade_sequence"] is False
    assert inventory["implemented"]["l2_depth_sequence"] is False
    assert inventory["implemented"]["true_order_flow_research_ready"] is False
    assert inventory["provider_calls_performed"] == 0
    assert inventory["broker_calls_performed"] == 0
    assert inventory["live_trading_authorized"] is False


def test_requirement_catalog_separates_proxy_and_measured_features() -> None:
    catalog = feature_requirements_catalog()

    assert catalog["ict_three_bar_fvg_candidate"]["measures_order_flow"] is False
    assert catalog["rolling_bar_vwap_proxy"]["evidence_class"] == "aggregate_bar_proxy"
    assert catalog["aggressor_trade_delta"]["measures_order_flow"] is True
    assert set(catalog["aggressor_trade_delta"]["required_streams"]) == {
        "trade",
        "quote",
    }
    assert catalog["displayed_book_imbalance"]["minimum_depth_levels"] == 5
    assert catalog["displayed_book_imbalance"]["measures_order_flow"] is False


def test_daily_ohlcv_supports_proxies_but_not_aggressor_flow() -> None:
    result = audit_order_flow_capability(
        {
            "datasets": [_daily_bar()],
            "requested_features": [
                "daily_volume_participation_proxy",
                "rolling_bar_vwap_proxy",
                "aggressor_trade_delta",
            ],
        },
        as_of=AS_OF,
    )

    assert result["features"]["daily_volume_participation_proxy"]["status"] == STATUS_SUPPORTED_PROXY
    assert result["features"]["rolling_bar_vwap_proxy"]["status"] == STATUS_SUPPORTED_PROXY
    flow = result["features"]["aggressor_trade_delta"]
    assert flow["status"] == STATUS_NOT_SUPPORTED
    assert "trade stream" in flow["missing_requirements"]
    assert "quote stream" in flow["missing_requirements"]
    assert result["true_order_flow_measured"] is False
    assert result["status"] == "FAIL"
    assert result["reliability_gate"]["passed"] is False
    assert "REQUEST NOT READY" in result["headline"]


def test_fvg_is_supported_only_as_a_frozen_bar_pattern_candidate() -> None:
    feature = "ict_three_bar_fvg_candidate"
    result = audit_order_flow_capability(
        {
            "datasets": [_daily_bar()],
            "requested_features": [feature],
            "feature_definitions": {feature: _definition(feature)},
            "provenance_attestation": _attestation(),
        },
        as_of=AS_OF,
    )

    evidence = result["features"][feature]
    assert evidence["status"] == STATUS_SUPPORTED_PROXY
    assert evidence["measures_order_flow"] is False
    assert result["status"] == "PASS"
    assert result["true_order_flow_measured"] is False
    assert any("institutional" in text.lower() for text in evidence["limitations"])
    assert result["evaluation_account_authorized"] is False


def test_fvg_without_frozen_objective_definition_fails_closed() -> None:
    feature = "ict_three_bar_fvg_candidate"
    result = audit_order_flow_capability(
        {"datasets": [_daily_bar()], "requested_features": [feature]},
        as_of=AS_OF,
    )

    assert result["features"][feature]["status"] == STATUS_NOT_SUPPORTED
    assert any(
        "frozen_before_evaluation" in item
        for item in result["features"][feature]["missing_requirements"]
    )


def test_complete_trade_quote_provenance_supports_measured_delta_with_limits() -> None:
    feature = "aggressor_trade_delta"
    result = audit_order_flow_capability(
        {
            "datasets": [_trade_stream(), _quote_stream()],
            "requested_features": [feature],
            "feature_definitions": {feature: _definition(feature)},
            "stream_alignment": _alignment(),
            "aggressor_classification": _classifier(),
            "provenance_attestation": _attestation(microstructure=True),
        },
        as_of=AS_OF,
    )

    measurement = result["features"][feature]
    assert measurement["status"] == STATUS_SUPPORTED_MEASUREMENT
    assert measurement["measures_order_flow"] is True
    assert result["true_order_flow_measured"] is True
    assert result["reliability_gate"]["passed"] is True
    assert any("classification" in text.lower() for text in measurement["limitations"])


def test_trade_level_vwap_is_measurement_but_not_order_flow() -> None:
    feature = "session_vwap_trade_benchmark"
    result = audit_order_flow_capability(
        {
            "datasets": [_trade_stream()],
            "requested_features": [feature],
            "feature_definitions": {feature: _definition(feature)},
            "provenance_attestation": _attestation(microstructure=True),
        },
        as_of=AS_OF,
    )

    measurement = result["features"][feature]
    assert measurement["status"] == STATUS_SUPPORTED_MEASUREMENT
    assert measurement["measures_order_flow"] is False
    assert result["true_order_flow_measured"] is False
    assert result["true_order_flow_features_supported"] == []
    assert "TRUE ORDER FLOW NOT MEASURED" in result["headline"]


def test_quote_snapshot_without_sequence_cannot_pass_as_order_flow() -> None:
    quote = _quote_stream()
    quote.update(
        {
            "source_name": "point-in-time snapshot",
            "sequence_preserved": False,
        }
    )
    feature = "aggressor_trade_delta"
    result = audit_order_flow_capability(
        {
            "datasets": [_trade_stream(), quote],
            "requested_features": [feature],
            "feature_definitions": {feature: _definition(feature)},
            "stream_alignment": _alignment(),
            "aggressor_classification": _classifier(),
            "provenance_attestation": _attestation(microstructure=True),
        },
        as_of=AS_OF,
    )

    assert result["features"][feature]["status"] == STATUS_NOT_SUPPORTED
    assert "sequence_preserved=true" in result["features"][feature]["missing_requirements"]


def test_depth_feature_requires_actual_depth_levels_and_update_semantics() -> None:
    feature = "displayed_book_imbalance"
    depth = {
        "source_name": "licensed L2 feed",
        "kind": "depth",
        "fields": ["timestamp", "side", "price", "size", "level", "action"],
        "as_of": "2025-03-15",
        "data_sha256": "f" * 64,
        "timestamp_ordered": True,
        "sequence_preserved": True,
        "timezone": "America/New_York",
        "session_calendar": "XNYS",
        "venue_coverage": ["NASDAQ"],
        "condition_policy_version": "depth-v1",
        "depth_levels": 1,
        "update_mode": "snapshot",
    }
    result = audit_order_flow_capability(
        {
            "datasets": [depth],
            "requested_features": [feature],
            "feature_definitions": {feature: _definition(feature)},
        },
        as_of=AS_OF,
    )

    assert result["features"][feature]["status"] == STATUS_NOT_SUPPORTED
    assert "depth_levels >= 5" in result["features"][feature]["missing_requirements"]


def test_future_dated_dataset_fails_provenance() -> None:
    bar = _daily_bar()
    bar["as_of"] = "2025-03-21"
    result = audit_order_flow_capability(
        {
            "datasets": [bar],
            "requested_features": ["daily_volume_participation_proxy"],
        },
        as_of=AS_OF,
    )

    feature = result["features"]["daily_volume_participation_proxy"]
    assert feature["status"] == STATUS_NOT_SUPPORTED
    assert "as_of not later than audit date" in feature["missing_requirements"]


def test_no_declared_feature_does_not_vacuously_pass() -> None:
    result = audit_order_flow_capability({"datasets": [_daily_bar()]}, as_of=AS_OF)

    assert result["status"] == "FAIL"
    assert result["reliability_gate"]["passed"] is False
    assert "no research features" in result["reliability_gate"]["reason"]


def test_supported_feature_without_verification_receipt_cannot_pass_reliability_gate() -> None:
    result = audit_order_flow_capability(
        {
            "datasets": [_daily_bar()],
            "requested_features": ["daily_volume_participation_proxy"],
        },
        as_of=AS_OF,
    )

    assert result["features"]["daily_volume_participation_proxy"]["status"] == STATUS_SUPPORTED_PROXY
    assert result["status"] == "FAIL"
    assert result["reliability_gate"]["passed"] is False
    assert "verification receipt" in result["reliability_gate"]["reason"]
    assert result["provenance_attestation"]["complete"] is False


def test_unknown_feature_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown requested feature"):
        audit_order_flow_capability(
            {"datasets": [_daily_bar()], "requested_features": ["magic_order_flow"]},
            as_of=AS_OF,
        )


def test_output_is_allowlisted_and_does_not_echo_credentials_or_paths() -> None:
    bar = _daily_bar()
    bar.update({"api_key": "do-not-echo", "cache_path": "/Users/example/private.csv"})
    result = audit_order_flow_capability(
        {
            "datasets": [bar],
            "requested_features": ["daily_volume_participation_proxy"],
            "password": "also-do-not-echo",
        },
        as_of=AS_OF,
    )
    encoded = json.dumps(result)

    assert "do-not-echo" not in encoded
    assert "also-do-not-echo" not in encoded
    assert "/Users/" not in encoded


def test_merge_feature_gate_can_only_preserve_or_downgrade_readiness() -> None:
    base = {
        "status": "EVAL_READY",
        "gates": {
            "historical": {
                "key": "historical",
                "passed": True,
                "phase": "research",
                "reason": "passed",
            }
        },
        "reasons": ["historical evidence passed"],
        "normalised_evidence": {},
        "evaluation_account_authorized": True,
        "live_trading_authorized": True,
    }
    failed = audit_order_flow_capability(
        {
            "datasets": [_daily_bar()],
            "requested_features": ["aggressor_trade_delta"],
        },
        as_of=AS_OF,
    )
    merged = merge_feature_gate(base, failed)

    assert merged["status"] == "NOT_READY"
    assert merged["total_gate_count"] == 2
    assert merged["passed_gate_count"] == 1
    assert "order_flow_feature_provenance" in merged["failed_gates"]
    assert merged["evaluation_account_authorized"] is False
    assert merged["live_trading_authorized"] is False
    assert merged["requires_human_approval"] is True


def test_passed_feature_gate_never_upgrades_broader_status() -> None:
    base = {
        "status": "PAPER_ONLY",
        "gates": {
            "historical": {
                "key": "historical",
                "passed": True,
                "phase": "research",
                "reason": "passed",
            }
        },
        "failed_gates": [],
        "normalised_evidence": {},
    }
    passed = audit_order_flow_capability(
        {
            "datasets": [_daily_bar()],
            "requested_features": ["daily_volume_participation_proxy"],
            "provenance_attestation": _attestation(),
        },
        as_of=AS_OF,
    )
    merged = merge_feature_gate(base, passed)

    assert merged["status"] == "PAPER_ONLY"
    assert merged["passed_gate_count"] == 2
    assert merged["failed_gates"] == []
    assert merged["evaluation_account_authorized"] is False
    assert merged["live_trading_authorized"] is False
