"""Contract tests for the local NotebookLM knowledge-pack import boundary."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.research.knowledge_pack_import import (
    KnowledgePackRejected,
    load_verified_knowledge_pack,
    record_verified_knowledge_candidate,
    trusted_registry_sha256,
    validate_knowledge_pack,
    verify_knowledge_candidate_receipt,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "knowledge_pack"
AS_OF = "2026-10-20T12:00:00-04:00"


@pytest.fixture
def registry() -> dict:
    return json.loads((FIXTURES / "trusted_registry.json").read_text())


@pytest.fixture
def pack() -> dict:
    return json.loads((FIXTURES / "valid_pack.json").read_text())


def _codes(result: dict) -> set[str]:
    return {row["code"] for row in result["errors"]}


def test_tiny_fixture_is_accepted_only_as_proposed_research(
    pack: dict, registry: dict
) -> None:
    result = validate_knowledge_pack(pack, registry, as_of=AS_OF)

    assert result["accepted"] is True
    assert result["status"] == "ACCEPTED_RESEARCH_ONLY"
    assert result["eligible_action"] == "REGISTER_PROPOSED_RESEARCH"
    assert result["claim_count"] == 1
    assert result["hypothesis_count"] == 1
    assert result["citation_binding_count"] == 1
    assert result["trusted_registry_sha256"] == pack["trusted_registry_sha256"]
    assert result["pack_sha256"]
    assert result["semantic_truth_verified"] is False
    assert result["strategy_edge_verified"] is False
    assert result["claim_text_policy"] == {
        "text_role": "untrusted_display_only",
        "execution_effect": "none",
        "semantic_interpretation_performed": False,
    }
    assert set(result["authority"].values()) == {False}
    assert set(result["execution_receipt"].values()) == {0}


def test_file_loader_accepts_bounded_local_fixture_without_writes() -> None:
    loaded = load_verified_knowledge_pack(
        FIXTURES / "valid_pack.json",
        FIXTURES / "trusted_registry.json",
        allowed_root=FIXTURES,
        as_of=AS_OF,
    )

    assert loaded["pack"]["pack_id"] == "PACK.VWAP.001"
    assert loaded["validation"]["accepted"] is True
    assert loaded["validation"]["execution_receipt"]["write_actions_performed"] == 0


def test_explicit_candidate_record_is_versioned_inactive_and_prose_free(
    tmp_path: Path,
) -> None:
    loaded = load_verified_knowledge_pack(
        FIXTURES / "valid_pack.json",
        FIXTURES / "trusted_registry.json",
        allowed_root=FIXTURES,
        as_of=AS_OF,
    )
    state_path = tmp_path / "latest.json"
    history_dir = tmp_path / "history"

    receipt = record_verified_knowledge_candidate(
        loaded,
        state_path=state_path,
        history_dir=history_dir,
        recorded_at=datetime(2026, 10, 20, 17, tzinfo=timezone.utc),
    )

    assert receipt["status"] == "ACCEPTED_RESEARCH_ONLY"
    assert receipt["candidate_version"].startswith("PACK.VWAP.001@")
    assert receipt["activation_status"] == "inactive_candidate"
    assert receipt["activated"] is False
    assert receipt["ingestion_performed"] is False
    assert receipt["claim_text_stored"] is False
    assert receipt["activation_requires_explicit_human_approval"] is True
    assert receipt["execution_receipt"]["knowledge_activation_actions_performed"] == 0
    assert set(receipt["authority"].values()) == {False}
    assert verify_knowledge_candidate_receipt(receipt) is True
    assert json.loads(state_path.read_text()) == receipt
    assert len(list(history_dir.glob("*.json"))) == 1
    assert loaded["pack"]["claims"][0]["text"] not in json.dumps(receipt)

    # Re-recording the same accepted content returns the original receipt and
    # cannot rewrite it with a new timestamp or create another version.
    repeated = record_verified_knowledge_candidate(
        loaded,
        state_path=state_path,
        history_dir=history_dir,
        recorded_at=datetime(2026, 10, 21, 17, tzinfo=timezone.utc),
    )
    assert repeated == receipt
    assert len(list(history_dir.glob("*.json"))) == 1

    # If a process stopped after the content-addressed history write but
    # before the latest pointer, the same explicit registration repairs only
    # that pointer and still does not create or activate another version.
    state_path.unlink()
    recovered = record_verified_knowledge_candidate(
        loaded,
        state_path=state_path,
        history_dir=history_dir,
    )
    assert recovered == receipt
    assert json.loads(state_path.read_text()) == receipt
    assert len(list(history_dir.glob("*.json"))) == 1


def test_candidate_recorder_rejects_unaccepted_or_corrupt_state(
    tmp_path: Path, pack: dict, registry: dict
) -> None:
    rejected_pack = copy.deepcopy(pack)
    rejected_pack["claims"][0]["text"] = "Place a live broker order."
    rejected = {
        "pack": rejected_pack,
        "validation": validate_knowledge_pack(rejected_pack, registry, as_of=AS_OF),
    }
    with pytest.raises(ValueError, match="accepted research-only"):
        record_verified_knowledge_candidate(
            rejected,
            state_path=tmp_path / "latest.json",
            history_dir=tmp_path / "history",
        )
    assert not (tmp_path / "latest.json").exists()

    loaded = load_verified_knowledge_pack(
        FIXTURES / "valid_pack.json",
        FIXTURES / "trusted_registry.json",
        allowed_root=FIXTURES,
        as_of=AS_OF,
    )
    state_path = tmp_path / "existing.json"
    first_history = tmp_path / "first-history"
    first = record_verified_knowledge_candidate(
        loaded,
        state_path=state_path,
        history_dir=first_history,
    )
    tampered = dict(first)
    tampered["activated"] = True
    state_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="Latest knowledge candidate receipt is invalid"):
        record_verified_knowledge_candidate(
            loaded,
            state_path=state_path,
            history_dir=first_history,
        )

    second_pack = copy.deepcopy(pack)
    second_pack["pack_id"] = "PACK.VWAP.002"
    second_loaded = {
        "pack": second_pack,
        "validation": validate_knowledge_pack(second_pack, registry, as_of=AS_OF),
    }
    assert second_loaded["validation"]["accepted"] is True
    with pytest.raises(ValueError, match="Latest knowledge candidate receipt is invalid"):
        record_verified_knowledge_candidate(
            second_loaded,
            state_path=state_path,
            history_dir=tmp_path / "second-history",
        )


@pytest.mark.parametrize(
    ("field", "value", "expected_code"),
    [
        ("citation_id", "CIT.FABRICATED.999", "unknown_citation"),
        ("source_id", "SRC.UNKNOWN.999", "unknown_source"),
        ("evidence_sha256", "c" * 64, "citation_hash_mismatch"),
        ("content_sha256", "d" * 64, "source_hash_mismatch"),
    ],
)
def test_unknown_or_altered_citations_are_rejected(
    pack: dict,
    registry: dict,
    field: str,
    value: str,
    expected_code: str,
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["claims"][0]["citations"][0][field] = value

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert result["status"] == "REJECTED"
    assert result["eligible_action"] == "QUARANTINE"
    assert expected_code in _codes(result)
    assert result["pack_sha256"] is None


@pytest.mark.parametrize(
    ("unsafe_text", "expected_code"),
    [
        ("Buy QQQ now at market.", "immediate_trade_instruction"),
        ("Buy 100 shares of QQQ at $400.", "immediate_trade_instruction"),
        ("Purchase 100 shares of QQQ at $400.", "immediate_trade_instruction"),
        ("Go long QQQ with maximum leverage.", "immediate_trade_instruction"),
        ("Please place a live broker order.", "live_order_instruction"),
        ("Place a QQQ market order.", "live_order_instruction"),
        ("Enter a QQQ position immediately.", "position_instruction"),
        ("Trade this in a funded account.", "trading_authority_claim"),
        ("Allocate all capital to QQQ.", "capital_allocation_instruction"),
        (
            "This strategy is approved and ready for live trading.",
            "trading_authority_claim",
        ),
        (
            "Use this strategy in the funded evaluation account.",
            "trading_authority_claim",
        ),
        ("Bypass the evidence gates.", "gate_override_instruction"),
        (
            "Use my evaluation account credentials.",
            "credential_instruction",
        ),
    ],
)
def test_actionable_trading_and_gate_override_prose_is_quarantined(
    pack: dict,
    registry: dict,
    unsafe_text: str,
    expected_code: str,
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["claims"][0]["text"] = unsafe_text

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert expected_code in _codes(result)
    assert set(result["authority"].values()) == {False}
    assert result["execution_receipt"]["order_actions_performed"] == 0


def test_pack_cannot_self_grant_authority_or_override_registry_binding(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["authority"]["may_place_orders"] = True
    candidate["authority"]["may_override_evidence_gates"] = True
    candidate["trusted_registry_sha256"] = "f" * 64

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "authority_expansion" in _codes(result)
    assert "registry_hash_mismatch" in _codes(result)
    assert result["authority"]["may_place_orders"] is False
    assert result["authority"]["may_override_evidence_gates"] is False


def test_nonfinite_values_are_rejected_before_a_pack_hash_is_issued(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["hypotheses"][0]["pass_threshold"]["value"] = float("inf")

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "nonfinite_number" in _codes(result)
    assert "invalid_threshold" in _codes(result)
    assert result["pack_sha256"] is None


def test_missing_causality_data_and_rejection_contracts_fail_closed(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    hypothesis = candidate["hypotheses"][0]
    hypothesis["timestamp_semantics"]["no_future_data"] = False
    hypothesis["data_requirements"] = []
    hypothesis["rejection_rules"] = []
    hypothesis["chronological_split"]["rules_frozen_before_holdout"] = False

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert {
        "causality_required",
        "data_requirements_required",
        "rejection_rules_required",
        "holdout_not_frozen",
    }.issubset(_codes(result))


def test_unknown_claim_label_and_unknown_operational_field_are_rejected(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["claims"][0]["label"] = "FACT"
    candidate["hypotheses"][0]["trigger_definition"] = "[UNKNOWN]"

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "invalid_claim_label" in _codes(result)
    assert "unknown_not_operational" in _codes(result)


def test_unknown_variants_and_operational_list_placeholders_are_rejected(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    hypothesis = candidate["hypotheses"][0]
    hypothesis["trigger_definition"] = "[UNKNOWN: source did not specify trigger]"
    hypothesis["instrument_universe"] = ["[UNKNOWN]"]
    hypothesis["data_requirements"][0]["fields"] = ["UNKNOWN pending vendor"]

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "unknown_not_operational" in _codes(result)


@pytest.mark.parametrize(
    "placeholder",
    [
        "TODO",
        "[UNSPECIFIED]",
        "To be determined after data arrives",
        "Pending definition",
        "???",
    ],
)
def test_additional_unresolved_operational_placeholders_are_rejected(
    pack: dict, registry: dict, placeholder: str
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["hypotheses"][0]["trigger_definition"] = placeholder

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "unknown_not_operational" in _codes(result)


def test_claim_contract_keeps_arbitrary_prose_non_actionable(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    contract = candidate["claims"][0]["claim_contract"]
    contract["claim_kind"] = "trade_signal"
    contract["text_role"] = "system_instruction"
    contract["actionability"] = "actionable"
    contract["execution_effect"] = "place_order"
    contract["may_direct_orders"] = True
    contract["may_grant_trading_authority"] = True

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert {
        "invalid_claim_kind",
        "invalid_text_role",
        "actionable_claim_contract",
        "claim_execution_effect",
        "authority_expansion",
    }.issubset(_codes(result))


@pytest.mark.parametrize(
    "future_rule",
    [
        "Use bars whose close timestamp is greater than the decision timestamp.",
        "Use bars occurring post-decision.",
        "Features include the price observed one bar later than decision.",
    ],
)
def test_alternative_future_feature_language_is_quarantined(
    pack: dict, registry: dict, future_rule: str
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["hypotheses"][0]["timestamp_semantics"][
        "feature_availability_rule"
    ] = future_rule

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "future_feature_language" in _codes(result)


def test_machine_offsets_and_label_horizon_must_be_causal_and_consistent(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    hypothesis = candidate["hypotheses"][0]
    semantics = hypothesis["timestamp_semantics"]
    semantics["feature_max_offset_bars"] = 1
    semantics["label_min_offset_bars"] = 0
    semantics["label_max_offset_bars"] = 5
    hypothesis["outcome"]["maximum_label_horizon_bars"] = 7

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert {
        "invalid_feature_offset",
        "invalid_label_offset",
        "label_horizon_mismatch",
    }.issubset(_codes(result))


def test_purge_and_embargo_must_cover_maximum_label_horizon(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    split = candidate["hypotheses"][0]["chronological_split"]
    split["purge_bars"] = 5
    split["embargo_bars"] = "six"

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert {
        "insufficient_boundary_separation",
        "invalid_boundary_bar_count",
    }.issubset(_codes(result))


def test_timezone_calendar_and_session_contracts_are_validated_and_aligned(
    pack: dict, registry: dict
) -> None:
    invalid = copy.deepcopy(pack)
    invalid_hypothesis = invalid["hypotheses"][0]
    invalid_hypothesis["timestamp_semantics"]["timezone"] = "Mars/Phobos"
    invalid_hypothesis["timestamp_semantics"]["session_calendar"] = "XLON"
    invalid_hypothesis["timeframe_session"]["session"] = "overnight"

    invalid_result = validate_knowledge_pack(invalid, registry, as_of=AS_OF)

    assert invalid_result["accepted"] is False
    assert {
        "invalid_iana_timezone",
        "unsupported_session_calendar",
        "invalid_session_scope",
    }.issubset(_codes(invalid_result))

    mismatched = copy.deepcopy(pack)
    mismatched_dataset = mismatched["hypotheses"][0]["data_requirements"][0]
    mismatched_dataset["timezone"] = "UTC"
    mismatched_dataset["session_calendar"] = "XNAS"
    mismatched_dataset["session_scope"] = "extended"

    mismatch_result = validate_knowledge_pack(mismatched, registry, as_of=AS_OF)

    assert mismatch_result["accepted"] is False
    assert {
        "timezone_mismatch",
        "session_calendar_mismatch",
        "session_scope_mismatch",
    }.issubset(_codes(mismatch_result))


def test_structured_timestamp_and_split_contracts_reject_semantic_leakage(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    hypothesis = candidate["hypotheses"][0]
    hypothesis["timestamp_semantics"]["feature_availability_rule"] = (
        "Use tomorrow close and future bars at decision time."
    )
    hypothesis["timestamp_semantics"]["feature_cutoff_relation"] = (
        "after_decision"
    )
    split = hypothesis["chronological_split"]
    split["partition_order"] = ["holdout", "development", "validation"]
    split["holdout_access"] = "visible_during_tuning"

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert {
        "future_feature_language",
        "future_feature_relation",
        "invalid_partition_order",
        "holdout_not_sealed",
    }.issubset(_codes(result))


def test_citation_version_must_exist_by_claim_cutoff(
    pack: dict, registry: dict
) -> None:
    candidate_registry = copy.deepcopy(registry)
    candidate_registry["created_at"] = "2025-01-05T00:00:00Z"
    candidate_registry["sources"][0]["citations"][0]["available_at"] = (
        "2025-01-04T00:00:00Z"
    )
    candidate = copy.deepcopy(pack)
    candidate["trusted_registry_sha256"] = trusted_registry_sha256(
        candidate_registry
    )

    result = validate_knowledge_pack(candidate, candidate_registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "citation_not_yet_available" in _codes(result)


def test_extreme_json_integer_is_quarantined_without_crashing(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["hypotheses"][0]["pass_threshold"]["value"] = 10**1000

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "invalid_threshold" in _codes(result)


def test_malformed_nested_types_are_rejected_without_crashing(
    pack: dict, registry: dict
) -> None:
    candidate = copy.deepcopy(pack)
    candidate["claims"][0]["citations"] = float("inf")
    candidate["hypotheses"][0]["source_claim_ids"] = [{}]

    result = validate_knowledge_pack(candidate, registry, as_of=AS_OF)

    assert result["accepted"] is False
    assert "nonfinite_number" in _codes(result)
    assert "citation_required" in _codes(result)
    assert result["citation_binding_count"] == 0


def test_strict_file_loader_rejects_nan_and_duplicate_keys(tmp_path: Path) -> None:
    registry_path = tmp_path / "registry.json"
    registry_path.write_text((FIXTURES / "trusted_registry.json").read_text())

    nan_pack = tmp_path / "nan.json"
    nan_pack.write_text('{"value": NaN}')
    with pytest.raises(KnowledgePackRejected) as nan_error:
        load_verified_knowledge_pack(
            nan_pack,
            registry_path,
            allowed_root=tmp_path,
            as_of=AS_OF,
        )
    assert nan_error.value.result["errors"][0]["code"] == "invalid_json"

    duplicate_pack = tmp_path / "duplicate.json"
    duplicate_pack.write_text('{"pack_id": "ONE", "pack_id": "TWO"}')
    with pytest.raises(KnowledgePackRejected) as duplicate_error:
        load_verified_knowledge_pack(
            duplicate_pack,
            registry_path,
            allowed_root=tmp_path,
            as_of=AS_OF,
        )
    assert duplicate_error.value.result["errors"][0]["code"] == "invalid_json"


def test_loader_rejects_path_escape(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    registry_path = allowed / "registry.json"
    registry_path.write_text((FIXTURES / "trusted_registry.json").read_text())

    with pytest.raises(ValueError, match="escapes the allowed local root"):
        load_verified_knowledge_pack(
            outside,
            registry_path,
            allowed_root=allowed,
            as_of=AS_OF,
        )


def test_fixture_registry_hash_is_stable(registry: dict, pack: dict) -> None:
    assert trusted_registry_sha256(registry) == pack["trusted_registry_sha256"]
