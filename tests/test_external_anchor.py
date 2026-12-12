"""Fail-closed tests for imported external anchor receipts."""

from __future__ import annotations

import base64
import hashlib

import pytest

from src.research.external_anchor import (
    ANCHOR_BINDING_KEYS,
    ANCHOR_SCHEMA,
    verify_external_anchor,
)
from src.research.reliability_evidence import canonical_sha256
from src.research.reviewer_attestation import canonical_payload_bytes


PUBLIC_KEY = bytes(reversed(range(32)))
KEY_ID = "anchor-provider-key-2026"
OWNER_ID = "thesisforge-owner"
PROVIDER_ID = "external-transparency-provider"
AS_OF = "2026-10-20T23:59:59+00:00"


def _signature(public_key: bytes, message: bytes) -> bytes:
    return hashlib.sha512(public_key + message).digest()


def _verifier(algorithm: str, public_key: bytes, message: bytes, signature: bytes) -> bool:
    return algorithm == "ed25519" and signature == _signature(public_key, message)


def _trust_store(*, subject: str = PROVIDER_ID, revoked: bool = False) -> dict:
    return {
        "schema_version": "thesisforge_trusted_public_keys_v1",
        "owner_id": OWNER_ID,
        "reviewer_keys": [],
        "anchor_provider_keys": [
            {
                "key_id": KEY_ID,
                "subject_id": subject,
                "algorithm": "ed25519",
                "public_key_base64": base64.b64encode(PUBLIC_KEY).decode("ascii"),
                "public_key_sha256": hashlib.sha256(PUBLIC_KEY).hexdigest(),
                "valid_from": "2026-01-01T00:00:00+00:00",
                "valid_until": "2027-01-01T00:00:00+00:00",
                "revoked": revoked,
            }
        ],
    }


def _bindings() -> dict:
    value = {
        "strategy_sha256": "a" * 64,
        "prospective_policy_sha256": "b" * 64,
        "prospective_manifest_sha256": "c" * 64,
        "ledger_sha256": "d" * 64,
        "ledger_tip_sha256": "e" * 64,
        "ledger_event_count": 73,
        "coverage_started_at": "2026-07-01T20:00:00+00:00",
        "coverage_ended_at": "2026-10-18T20:00:00+00:00",
    }
    assert set(value) == set(ANCHOR_BINDING_KEYS)
    return value


def _receipt(*, payload_changes: dict | None = None) -> dict:
    payload = {
        "receipt_id": "anchor-qqq-20261020",
        "provider_id": PROVIDER_ID,
        "owner_id": OWNER_ID,
        "issued_at": "2026-10-20T12:05:00+00:00",
        "anchored_at": "2026-10-20T12:00:00+00:00",
        "bindings": _bindings(),
        "external_proof": {
            "proof_type": "transparency_log_inclusion",
            "provider_reference": "entry-982177",
            "evidence_locator": "https://transparency.example/entry/982177",
            "proof_sha256": "f" * 64,
        },
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }
    if payload_changes:
        payload.update(payload_changes)
    return _envelope(payload)


def _envelope(payload: dict) -> dict:
    return {
        "schema_version": ANCHOR_SCHEMA,
        "payload": payload,
        "payload_sha256": canonical_sha256(payload),
        "signature": {
            "algorithm": "ed25519",
            "key_id": KEY_ID,
            "signature_base64": base64.b64encode(
                _signature(PUBLIC_KEY, canonical_payload_bytes(payload))
            ).decode("ascii"),
        },
    }


def _resign(receipt: dict) -> None:
    fresh = _envelope(receipt["payload"])
    receipt.update(fresh)


def _verify(receipt: dict, *, expected: dict | None = None, trust: dict | None = None) -> dict:
    return verify_external_anchor(
        receipt,
        expected_bindings=expected or _bindings(),
        as_of=AS_OF,
        trust_store=trust or _trust_store(),
        signature_verifier=_verifier,
    )


def test_valid_external_anchor_is_verified_without_granting_authority() -> None:
    result = _verify(_receipt())
    assert result["verified"] is True
    assert result["signature_verified"] is True
    assert result["external_proof_present"] is True
    assert result["external_anchor_verified"] is True
    assert result["local_hash_chain_is_independently_immutable"] is False
    assert result["evaluation_account_authorized"] is False
    assert result["live_trading_authorized"] is False
    assert result["order_authority"] is False


def test_local_hash_chain_without_external_signed_proof_never_verifies() -> None:
    local_claim = {
        "ledger_sha256": "d" * 64,
        "ledger_tip_sha256": "e" * 64,
        "local_hash_chain_valid": True,
    }
    result = _verify(local_claim)
    assert result["verified"] is False
    assert result["external_anchor_verified"] is False
    assert result["signature_verified"] is False


@pytest.mark.parametrize(
    "field",
    [
        "proof_type",
        "provider_reference",
        "evidence_locator",
        "proof_sha256",
    ],
)
def test_missing_external_proof_field_fails_closed(field: str) -> None:
    receipt = _receipt()
    del receipt["payload"]["external_proof"][field]
    _resign(receipt)
    result = _verify(receipt)
    assert result["verified"] is False
    assert result["external_anchor_verified"] is False


def test_empty_or_unsupported_external_proof_fails_even_with_valid_signature() -> None:
    receipt = _receipt()
    receipt["payload"]["external_proof"].update(
        {
            "proof_type": "local_hash_file",
            "provider_reference": "",
            "evidence_locator": "file:///tmp/local.json",
        }
    )
    _resign(receipt)
    result = _verify(receipt)
    assert result["verified"] is False
    assert result["external_proof_present"] is False


def test_strategy_policy_ledger_tip_and_count_mismatches_fail_closed() -> None:
    for field in (
        "strategy_sha256",
        "prospective_policy_sha256",
        "ledger_tip_sha256",
        "ledger_event_count",
    ):
        expected = _bindings()
        expected[field] = 74 if field == "ledger_event_count" else "1" * 64
        result = _verify(_receipt(), expected=expected)
        assert result["verified"] is False
        assert f"evidence binding mismatch: {field}" in result["errors"]


def test_future_invalid_chronology_unknown_revoked_and_owner_provider_collision_fail() -> None:
    future = _receipt(payload_changes={"issued_at": "2026-10-21T00:00:00+00:00"})
    assert _verify(future)["verified"] is False

    early_anchor = _receipt(payload_changes={"anchored_at": "2026-08-01T00:00:00+00:00"})
    early_result = _verify(early_anchor)
    assert early_result["verified"] is False
    assert "external-anchor chronology is invalid" in early_result["errors"]

    unknown = _receipt()
    unknown["signature"]["key_id"] = "unknown"
    assert _verify(unknown)["verified"] is False

    assert _verify(_receipt(), trust=_trust_store(revoked=True))["verified"] is False

    collision = _receipt(payload_changes={"provider_id": OWNER_ID})
    collision_result = _verify(collision, trust=_trust_store(subject=OWNER_ID))
    assert collision_result["verified"] is False
    assert "anchor provider and owner identities must be distinct" in collision_result["errors"]


def test_tampering_or_unsafe_authority_claim_fails_closed() -> None:
    tampered = _receipt()
    tampered["payload"]["bindings"]["ledger_tip_sha256"] = "1" * 64
    tampered_result = _verify(tampered)
    assert tampered_result["verified"] is False
    assert any("payload hash" in error for error in tampered_result["errors"])

    unsafe = _receipt(payload_changes={"evaluation_account_authorized": True})
    unsafe_result = _verify(unsafe)
    assert unsafe_result["verified"] is False
    assert "anchor receipt contains unsafe authority claims" in unsafe_result["errors"]


def test_default_crypto_path_does_not_accept_test_signature() -> None:
    result = verify_external_anchor(
        _receipt(),
        expected_bindings=_bindings(),
        as_of=AS_OF,
        trust_store=_trust_store(),
    )
    assert result["verified"] is False
    assert result["signature_verified"] is False
