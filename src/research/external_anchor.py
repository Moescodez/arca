"""Offline verification of signed external prospective-ledger anchors.

An anchor receipt is accepted only when a separately pinned external provider
signs the exact strategy, policies, manifest, full ledger, chain tip, count,
and observation interval.  No network lookups are made.  A local hash chain by
itself can never satisfy this verifier.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from src.research.reviewer_attestation import (
    DEFAULT_TRUST_STORE,
    SignatureVerifier,
    _as_of,
    _closed_keys,
    _hex_hash,
    _identity,
    _load_json_object,
    _load_trust_store,
    _positive_int,
    _timestamp,
    _verify_signed_envelope,
)


ANCHOR_SCHEMA = "thesisforge_external_anchor_receipt_v1"
VERIFIER_VERSION = "external_anchor_verifier_v1"
ANCHOR_BINDING_KEYS = frozenset(
    {
        "strategy_sha256",
        "prospective_policy_sha256",
        "prospective_manifest_sha256",
        "ledger_sha256",
        "ledger_tip_sha256",
        "ledger_event_count",
        "coverage_started_at",
        "coverage_ended_at",
    }
)
_PAYLOAD_KEYS = frozenset(
    {
        "receipt_id",
        "provider_id",
        "owner_id",
        "issued_at",
        "anchored_at",
        "bindings",
        "external_proof",
        "research_only",
        "evaluation_account_authorized",
        "live_trading_authorized",
        "order_authority",
    }
)
_PROOF_KEYS = frozenset(
    {"proof_type", "provider_reference", "evidence_locator", "proof_sha256"}
)
_LOCATOR = re.compile(r"^(?:https://|urn:)[^\s]{1,1000}$")
_PROOF_TYPES = {
    "transparency_log_inclusion",
    "notary_receipt",
    "timestamp_authority_receipt",
    "independent_custodian_receipt",
}


def _binding_matches(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in sorted(ANCHOR_BINDING_KEYS):
        if field not in expected:
            errors.append(f"expected binding missing: {field}")
        elif actual.get(field) != expected.get(field):
            errors.append(f"evidence binding mismatch: {field}")
    if set(str(key) for key in expected) != set(ANCHOR_BINDING_KEYS):
        errors.append("expected bindings must use the exact closed anchor schema")
    return errors


def verify_external_anchor(
    receipt: Mapping[str, Any] | Path | str,
    *,
    expected_bindings: Mapping[str, Any],
    as_of: Any,
    trust_store: Mapping[str, Any] | Path | str = DEFAULT_TRUST_STORE,
    signature_verifier: SignatureVerifier | None = None,
) -> dict[str, Any]:
    """Verify a provider-signed external anchor without network access."""
    errors: list[str] = []
    trust_hash: str | None = None
    payload: Mapping[str, Any] | None = None
    signature_verified = False
    external_proof_present = False
    try:
        trusted_now = _as_of(as_of)
        store, trust_hash = _load_trust_store(trust_store)
        document = _load_json_object(receipt, label="external anchor receipt")
        payload, _, envelope_errors, signature_verified = _verify_signed_envelope(
            document,
            schema_version=ANCHOR_SCHEMA,
            payload_keys=_PAYLOAD_KEYS,
            identity_field="provider_id",
            trust_collection="anchor_provider_keys",
            as_of=trusted_now,
            store=store,
            signature_verifier=signature_verifier,
        )
        errors.extend(envelope_errors)
        if payload is not None:
            _identity(payload.get("receipt_id"), field="receipt_id")
            provider_id = _identity(payload.get("provider_id"), field="provider_id")
            owner_id = _identity(payload.get("owner_id"), field="owner_id")
            if store.get("owner_id") != owner_id:
                errors.append("owner identity does not match the pinned trust store")
            if provider_id == owner_id:
                errors.append("anchor provider and owner identities must be distinct")
            issued = _timestamp(payload.get("issued_at"), field="issued_at")
            anchored = _timestamp(payload.get("anchored_at"), field="anchored_at")
            bindings = _closed_keys(
                payload.get("bindings"), ANCHOR_BINDING_KEYS, field="bindings"
            )
            for field in ANCHOR_BINDING_KEYS - {
                "ledger_event_count", "coverage_started_at", "coverage_ended_at"
            }:
                _hex_hash(bindings.get(field), field=f"bindings.{field}")
            _positive_int(bindings.get("ledger_event_count"), field="bindings.ledger_event_count")
            coverage_start = _timestamp(
                bindings.get("coverage_started_at"), field="bindings.coverage_started_at"
            )
            coverage_end = _timestamp(
                bindings.get("coverage_ended_at"), field="bindings.coverage_ended_at"
            )
            if not coverage_start <= coverage_end <= anchored <= issued <= trusted_now:
                errors.append("external-anchor chronology is invalid")
            errors.extend(_binding_matches(bindings, expected_bindings))
            proof = _closed_keys(
                payload.get("external_proof"), _PROOF_KEYS, field="external_proof"
            )
            if proof.get("proof_type") not in _PROOF_TYPES:
                errors.append("external proof type is unsupported")
            if not str(proof.get("provider_reference") or "").strip():
                errors.append("external provider reference is missing")
            if not _LOCATOR.fullmatch(str(proof.get("evidence_locator") or "").strip()):
                errors.append("external evidence locator must be an HTTPS URL or URN")
            _hex_hash(proof.get("proof_sha256"), field="external_proof.proof_sha256")
            external_proof_present = not any(
                message.startswith("external proof")
                or message.startswith("external provider")
                or message.startswith("external evidence")
                for message in errors
            )
            if (
                payload.get("research_only") is not True
                or payload.get("evaluation_account_authorized") is not False
                or payload.get("live_trading_authorized") is not False
                or payload.get("order_authority") is not False
            ):
                errors.append("anchor receipt contains unsafe authority claims")
    except (TypeError, ValueError, OSError) as exc:
        errors.append(str(exc))

    verified = bool(
        signature_verified and external_proof_present and payload is not None and not errors
    )
    return {
        "schema_version": "thesisforge_external_anchor_verification_v1",
        "verifier_version": VERIFIER_VERSION,
        "verified": verified,
        "signature_verified": bool(signature_verified),
        "external_proof_present": bool(external_proof_present),
        "provider_id": payload.get("provider_id") if payload is not None else None,
        "owner_id": payload.get("owner_id") if payload is not None else None,
        "trust_store_sha256": trust_hash,
        "errors": errors,
        "local_hash_chain_is_independently_immutable": False,
        "external_anchor_verified": verified,
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }


__all__ = [
    "ANCHOR_BINDING_KEYS",
    "ANCHOR_SCHEMA",
    "verify_external_anchor",
]
