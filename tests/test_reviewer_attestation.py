"""Fail-closed tests for imported independent-review attestations."""

from __future__ import annotations

import base64
import copy
import hashlib

import pytest

from src.research.reliability_evidence import canonical_sha256
from src.research.reviewer_attestation import (
    ATTESTATION_SCHEMA,
    REVIEW_COVERAGE_KEYS,
    canonical_payload_bytes,
    verify_reviewer_attestation,
)


PUBLIC_KEY = bytes(range(32))
KEY_ID = "review-key-2026"
OWNER_ID = "thesisforge-owner"
REVIEWER_ID = "independent-review-lab"
AS_OF = "2026-10-20T23:59:59+00:00"


def _test_signature(public_key: bytes, message: bytes) -> bytes:
    # Test-double format only. Production does not implement or accept this as
    # an algorithm; acceptance requires the explicitly injected verifier.
    return hashlib.sha512(public_key + message).digest()


def _test_verifier(
    algorithm: str, public_key: bytes, message: bytes, signature: bytes
) -> bool:
    return algorithm == "ed25519" and signature == _test_signature(public_key, message)


def _key(subject_id: str = REVIEWER_ID) -> dict:
    return {
        "key_id": KEY_ID,
        "subject_id": subject_id,
        "algorithm": "ed25519",
        "public_key_base64": base64.b64encode(PUBLIC_KEY).decode("ascii"),
        "public_key_sha256": hashlib.sha256(PUBLIC_KEY).hexdigest(),
        "valid_from": "2026-01-01T00:00:00+00:00",
        "valid_until": "2027-01-01T00:00:00+00:00",
        "revoked": False,
    }


def _trust_store(*, owner_id: str | None = OWNER_ID, keys: list[dict] | None = None) -> dict:
    return {
        "schema_version": "thesisforge_trusted_public_keys_v1",
        "owner_id": owner_id,
        "reviewer_keys": [_key()] if keys is None else keys,
        "anchor_provider_keys": [],
    }


def _coverage() -> dict:
    values = {
        "review_packet_sha256": "1" * 64,
        "strategy_sha256": "2" * 64,
        "reliability_policy_sha256": "3" * 64,
        "prospective_policy_sha256": "4" * 64,
        "prospective_manifest_sha256": "5" * 64,
        "ledger_sha256": "6" * 64,
        "ledger_tip_sha256": "7" * 64,
        "ledger_event_count": 41,
        "coverage_started_at": "2026-08-01T20:00:00+00:00",
        "coverage_ended_at": "2026-10-18T20:00:00+00:00",
    }
    assert set(values) == set(REVIEW_COVERAGE_KEYS)
    return values


def _document(*, payload_changes: dict | None = None) -> dict:
    payload = {
        "attestation_id": "attestation-qqq-20261020",
        "reviewer_id": REVIEWER_ID,
        "owner_id": OWNER_ID,
        "issued_at": "2026-10-20T16:00:00+00:00",
        "reviewed_at": "2026-10-20T15:30:00+00:00",
        "decision": "APPROVED",
        "coverage": _coverage(),
        "review_method": {
            "source_hashes_recomputed": True,
            "strategy_replayed": True,
            "policy_reviewed": True,
            "ledger_chain_recomputed": True,
            "coverage_recomputed": True,
        },
        "conflict_disclosure": {
            "disclosed": True,
            "independent_of_owner": True,
            "financial_interest": False,
            "details": "No financial, employment, or control relationship.",
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }
    if payload_changes:
        payload.update(payload_changes)
    message = canonical_payload_bytes(payload)
    return {
        "schema_version": ATTESTATION_SCHEMA,
        "payload": payload,
        "payload_sha256": canonical_sha256(payload),
        "signature": {
            "algorithm": "ed25519",
            "key_id": KEY_ID,
            "signature_base64": base64.b64encode(
                _test_signature(PUBLIC_KEY, message)
            ).decode("ascii"),
        },
    }


def _resign(document: dict) -> None:
    document["payload_sha256"] = canonical_sha256(document["payload"])
    document["signature"]["signature_base64"] = base64.b64encode(
        _test_signature(PUBLIC_KEY, canonical_payload_bytes(document["payload"]))
    ).decode("ascii")


def _verify(document: dict, **kwargs) -> dict:
    return verify_reviewer_attestation(
        document,
        expected_bindings=_coverage(),
        as_of=AS_OF,
        trust_store=_trust_store(),
        signature_verifier=_test_verifier,
        **kwargs,
    )


def test_valid_pinned_attestation_verifies_but_grants_no_authority() -> None:
    result = _verify(_document())

    assert result["verified"] is True
    assert result["signature_verified"] is True
    assert result["approved"] is True
    assert result["independent_attestation_present"] is True
    assert result["evaluation_account_authorized"] is False
    assert result["live_trading_authorized"] is False
    assert result["order_authority"] is False
    assert result["errors"] == []


@pytest.mark.parametrize(
    ("mutation", "error_fragment"),
    [
        (lambda doc: doc["payload"].update({"decision": "REJECTED"}), "canonical payload hash mismatch"),
        (lambda doc: doc["signature"].update({"signature_base64": base64.b64encode(b"x" * 64).decode()}), "digital signature"),
        (lambda doc: doc["signature"].update({"key_id": "unknown-key"}), "not pinned"),
    ],
)
def test_tampering_invalid_signature_and_unknown_key_fail_closed(mutation, error_fragment) -> None:
    document = _document()
    mutation(document)
    result = _verify(document)

    assert result["verified"] is False
    assert result["approved"] is False
    assert any(error_fragment in error for error in result["errors"])


def test_missing_crypto_backend_or_uninjected_test_verifier_stays_unverified() -> None:
    result = verify_reviewer_attestation(
        _document(),
        expected_bindings=_coverage(),
        as_of=AS_OF,
        trust_store=_trust_store(),
    )
    assert result["verified"] is False
    assert result["signature_verified"] is False


def test_future_timestamp_and_invalid_chronology_fail_even_when_resigned() -> None:
    future = _document(payload_changes={"issued_at": "2026-10-21T00:00:00+00:00"})
    future_result = _verify(future)
    assert future_result["verified"] is False
    assert any("future-dated" in error for error in future_result["errors"])

    chronology = _document(payload_changes={"reviewed_at": "2026-09-01T00:00:00+00:00"})
    chronology_result = _verify(chronology)
    assert chronology_result["verified"] is False
    assert "attestation chronology is invalid" in chronology_result["errors"]


def test_owner_reviewer_collision_and_binding_mismatch_fail_closed() -> None:
    same_identity = _document(payload_changes={"reviewer_id": OWNER_ID})
    same_result = verify_reviewer_attestation(
        same_identity,
        expected_bindings=_coverage(),
        as_of=AS_OF,
        trust_store=_trust_store(keys=[_key(subject_id=OWNER_ID)]),
        signature_verifier=_test_verifier,
    )
    assert same_result["verified"] is False
    assert "reviewer and owner identities must be distinct" in same_result["errors"]

    mismatched = _coverage()
    mismatched["ledger_tip_sha256"] = "9" * 64
    mismatch_result = verify_reviewer_attestation(
        _document(),
        expected_bindings=mismatched,
        as_of=AS_OF,
        trust_store=_trust_store(),
        signature_verifier=_test_verifier,
    )
    assert mismatch_result["verified"] is False
    assert "evidence binding mismatch: ledger_tip_sha256" in mismatch_result["errors"]


def test_incomplete_coverage_conflict_or_authority_claim_fails_closed() -> None:
    incomplete = _document()
    del incomplete["payload"]["coverage"]["ledger_tip_sha256"]
    _resign(incomplete)
    assert _verify(incomplete)["verified"] is False

    conflict = _document()
    conflict["payload"]["conflict_disclosure"]["financial_interest"] = True
    _resign(conflict)
    conflict_result = _verify(conflict)
    assert conflict_result["verified"] is False
    assert any("independence" in error for error in conflict_result["errors"])

    unsafe = _document(payload_changes={"order_authority": True})
    unsafe_result = _verify(unsafe)
    assert unsafe_result["verified"] is False
    assert "attestation contains unsafe authority claims" in unsafe_result["errors"]


def test_empty_checked_in_trust_store_fails_unknown_key() -> None:
    result = verify_reviewer_attestation(
        _document(),
        expected_bindings=_coverage(),
        as_of=AS_OF,
        signature_verifier=_test_verifier,
    )
    assert result["verified"] is False
    assert any("not pinned" in error for error in result["errors"])


def test_mapping_input_is_not_mutated() -> None:
    document = _document()
    before = copy.deepcopy(document)
    _verify(document)
    assert document == before
