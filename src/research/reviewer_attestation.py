"""Offline verification for externally signed reviewer attestations.

This module is intentionally verification-only.  It never creates keys, signs
documents, writes a trust store, calls a network service, or converts a local
content hash into proof of independent review.  The checked-in trust store is
empty by default, so an installation remains fail-closed until an operator
pins independently obtained public-key material.

Signed payloads use canonical JSON (UTF-8, sorted keys, no insignificant
whitespace) as the signature message.  ``payload_sha256`` is a convenience
binding and is checked independently; it is not a signature.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from src.research.bounded_io import read_bounded_regular_file
from src.research.reliability_evidence import canonical_sha256


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TRUST_STORE = ROOT / "configs" / "trusted_reviewer_keys.json"
TRUST_STORE_SCHEMA = "thesisforge_trusted_public_keys_v1"
ATTESTATION_SCHEMA = "thesisforge_reviewer_attestation_v1"
VERIFIER_VERSION = "reviewer_attestation_verifier_v1"
MAX_JSON_BYTES = 1_000_000

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_IDENTITY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,199}$")
_KEY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,199}$")

SignatureVerifier = Callable[[str, bytes, bytes, bytes], bool]

_SIGNED_DOCUMENT_KEYS = frozenset(
    {"schema_version", "payload", "payload_sha256", "signature"}
)
_SIGNATURE_KEYS = frozenset({"algorithm", "key_id", "signature_base64"})
_TRUST_STORE_KEYS = frozenset(
    {"schema_version", "owner_id", "reviewer_keys", "anchor_provider_keys"}
)
_TRUST_KEY_KEYS = frozenset(
    {
        "key_id",
        "subject_id",
        "algorithm",
        "public_key_base64",
        "public_key_sha256",
        "valid_from",
        "valid_until",
        "revoked",
    }
)
_ATTESTATION_PAYLOAD_KEYS = frozenset(
    {
        "attestation_id",
        "reviewer_id",
        "owner_id",
        "issued_at",
        "reviewed_at",
        "decision",
        "coverage",
        "review_method",
        "conflict_disclosure",
        "research_only",
        "evaluation_account_authorized",
        "live_trading_authorized",
        "order_authority",
    }
)
REVIEW_COVERAGE_KEYS = frozenset(
    {
        "review_packet_sha256",
        "strategy_sha256",
        "reliability_policy_sha256",
        "prospective_policy_sha256",
        "prospective_manifest_sha256",
        "ledger_sha256",
        "ledger_tip_sha256",
        "ledger_event_count",
        "coverage_started_at",
        "coverage_ended_at",
    }
)
_REVIEW_METHOD_KEYS = frozenset(
    {
        "source_hashes_recomputed",
        "strategy_replayed",
        "policy_reviewed",
        "ledger_chain_recomputed",
        "coverage_recomputed",
    }
)
_CONFLICT_KEYS = frozenset(
    {"disclosed", "independent_of_owner", "financial_interest", "details"}
)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _strict_json(payload: bytes) -> Any:
    value = json.loads(
        payload,
        object_pairs_hook=_unique_pairs,
        parse_constant=lambda item: (_ for _ in ()).throw(
            ValueError(f"invalid JSON constant: {item}")
        ),
    )
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("non-finite JSON number")
        if isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return value


def canonical_payload_bytes(payload: Mapping[str, Any]) -> bytes:
    """Return the exact bytes covered by an attestation signature."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _load_json_object(value: Mapping[str, Any] | Path | str, *, label: str) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    path = Path(value).expanduser()
    raw = read_bounded_regular_file(
        path,
        maximum_bytes=MAX_JSON_BYTES,
        label=label,
        root=path.parent,
    )
    parsed = _strict_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return parsed


def _timestamp(value: Any, *, field: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return stamp.astimezone(timezone.utc)


def _as_of(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of datetime must include a timezone")
        return value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time.max, tzinfo=timezone.utc)
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.combine(date.fromisoformat(text), time.max, tzinfo=timezone.utc)
    return _timestamp(text, field="as_of")


def _closed_keys(value: Any, expected: frozenset[str], *, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object")
    observed = frozenset(str(key) for key in value)
    if observed != expected:
        missing = sorted(expected - observed)
        extra = sorted(observed - expected)
        raise ValueError(f"{field} keys mismatch; missing={missing}, extra={extra}")
    return value


def _identity(value: Any, *, field: str) -> str:
    text = str(value or "").strip()
    if not _IDENTITY.fullmatch(text):
        raise ValueError(f"{field} is invalid")
    return text


def _hex_hash(value: Any, *, field: str) -> str:
    text = str(value or "").strip().lower()
    if not _SHA256.fullmatch(text):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return text


def _positive_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def _decode_base64(value: Any, *, field: str) -> bytes:
    text = str(value or "").strip()
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{field} must be strict base64") from exc
    if not decoded:
        raise ValueError(f"{field} may not be empty")
    return decoded


def _load_trust_store(
    value: Mapping[str, Any] | Path | str,
) -> tuple[dict[str, Any], str]:
    store = _load_json_object(value, label="trusted public-key store")
    _closed_keys(store, _TRUST_STORE_KEYS, field="trust_store")
    if store.get("schema_version") != TRUST_STORE_SCHEMA:
        raise ValueError("unsupported trust-store schema")
    owner = store.get("owner_id")
    if owner is not None:
        _identity(owner, field="trust_store.owner_id")
    seen: set[str] = set()
    for collection_name in ("reviewer_keys", "anchor_provider_keys"):
        records = store.get(collection_name)
        if not isinstance(records, list):
            raise ValueError(f"trust_store.{collection_name} must be a list")
        for position, record in enumerate(records):
            item = _closed_keys(
                record,
                _TRUST_KEY_KEYS,
                field=f"trust_store.{collection_name}[{position}]",
            )
            key_id = _identity(item.get("key_id"), field="key_id")
            if not _KEY_ID.fullmatch(key_id) or key_id in seen:
                raise ValueError("trust-store key_id is invalid or duplicated")
            seen.add(key_id)
            _identity(item.get("subject_id"), field="subject_id")
            if item.get("algorithm") != "ed25519":
                raise ValueError("only ed25519 trust records are supported")
            public_key = _decode_base64(
                item.get("public_key_base64"), field="public_key_base64"
            )
            claimed = _hex_hash(item.get("public_key_sha256"), field="public_key_sha256")
            if not hmac.compare_digest(hashlib.sha256(public_key).hexdigest(), claimed):
                raise ValueError("public-key fingerprint mismatch")
            valid_from = _timestamp(item.get("valid_from"), field="valid_from")
            valid_until = _timestamp(item.get("valid_until"), field="valid_until")
            if valid_from >= valid_until:
                raise ValueError("trust-key validity window is invalid")
            if not isinstance(item.get("revoked"), bool):
                raise ValueError("trust-key revoked must be boolean")
    return store, canonical_sha256(store)


def _default_signature_verifier(
    algorithm: str,
    public_key: bytes,
    message: bytes,
    signature: bytes,
) -> bool:
    """Verify Ed25519 when a real backend is installed; otherwise fail closed."""
    if algorithm != "ed25519" or len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except (InvalidSignature, ValueError):
        return False
    return True


def _find_key(
    store: Mapping[str, Any], *, collection: str, key_id: str
) -> Mapping[str, Any] | None:
    records = store.get(collection)
    if not isinstance(records, list):
        return None
    matches = [row for row in records if isinstance(row, Mapping) and row.get("key_id") == key_id]
    return matches[0] if len(matches) == 1 else None


def _verify_signed_envelope(
    document: Mapping[str, Any],
    *,
    schema_version: str,
    payload_keys: frozenset[str],
    identity_field: str,
    trust_collection: str,
    as_of: datetime,
    store: Mapping[str, Any],
    signature_verifier: SignatureVerifier | None,
) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None, list[str], bool]:
    errors: list[str] = []
    try:
        _closed_keys(document, _SIGNED_DOCUMENT_KEYS, field="signed_document")
        if document.get("schema_version") != schema_version:
            raise ValueError("unsupported signed-document schema")
        payload = _closed_keys(document.get("payload"), payload_keys, field="payload")
        signature = _closed_keys(document.get("signature"), _SIGNATURE_KEYS, field="signature")
        payload_hash = _hex_hash(document.get("payload_sha256"), field="payload_sha256")
        observed_hash = canonical_sha256(payload)
        if not hmac.compare_digest(payload_hash, observed_hash):
            raise ValueError("canonical payload hash mismatch")
        key_id = _identity(signature.get("key_id"), field="signature.key_id")
        if signature.get("algorithm") != "ed25519":
            raise ValueError("unsupported signature algorithm")
        record = _find_key(store, collection=trust_collection, key_id=key_id)
        if record is None:
            raise ValueError("signature key is not pinned for this role")
        if payload.get(identity_field) != record.get("subject_id"):
            raise ValueError("signer identity does not match pinned key subject")
        issued_at = _timestamp(payload.get("issued_at"), field="issued_at")
        valid_from = _timestamp(record.get("valid_from"), field="valid_from")
        valid_until = _timestamp(record.get("valid_until"), field="valid_until")
        if record.get("revoked") is not False:
            raise ValueError("signature key is revoked")
        if not valid_from <= issued_at < valid_until:
            raise ValueError("signature was issued outside the pinned key validity window")
        if issued_at > as_of:
            raise ValueError("signed document is future-dated")
        public_key = _decode_base64(record.get("public_key_base64"), field="public_key_base64")
        signature_bytes = _decode_base64(
            signature.get("signature_base64"), field="signature.signature_base64"
        )
        verifier = signature_verifier or _default_signature_verifier
        try:
            signature_ok = verifier(
                "ed25519", public_key, canonical_payload_bytes(payload), signature_bytes
            ) is True
        except Exception:
            signature_ok = False
        if not signature_ok:
            raise ValueError("digital signature verification failed or backend unavailable")
        return payload, record, errors, True
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
        return None, None, errors, False


def _binding_matches(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in sorted(REVIEW_COVERAGE_KEYS):
        if field not in expected:
            errors.append(f"expected binding missing: {field}")
        elif actual.get(field) != expected.get(field):
            errors.append(f"evidence binding mismatch: {field}")
    if set(str(key) for key in expected) != set(REVIEW_COVERAGE_KEYS):
        errors.append("expected bindings must use the exact closed coverage schema")
    return errors


def verify_reviewer_attestation(
    attestation: Mapping[str, Any] | Path | str,
    *,
    expected_bindings: Mapping[str, Any],
    as_of: Any,
    trust_store: Mapping[str, Any] | Path | str = DEFAULT_TRUST_STORE,
    signature_verifier: SignatureVerifier | None = None,
) -> dict[str, Any]:
    """Verify one imported reviewer attestation entirely offline.

    ``verified`` means the signed evidence contract is authentic and complete;
    ``approved`` additionally requires an ``APPROVED`` reviewer decision.  Even
    an approved attestation grants no trading or account authority.
    """
    errors: list[str] = []
    trust_hash: str | None = None
    payload: Mapping[str, Any] | None = None
    signature_verified = False
    try:
        trusted_now = _as_of(as_of)
        store, trust_hash = _load_trust_store(trust_store)
        document = _load_json_object(attestation, label="reviewer attestation")
        payload, _, envelope_errors, signature_verified = _verify_signed_envelope(
            document,
            schema_version=ATTESTATION_SCHEMA,
            payload_keys=_ATTESTATION_PAYLOAD_KEYS,
            identity_field="reviewer_id",
            trust_collection="reviewer_keys",
            as_of=trusted_now,
            store=store,
            signature_verifier=signature_verifier,
        )
        errors.extend(envelope_errors)
        if payload is not None:
            _identity(payload.get("attestation_id"), field="attestation_id")
            reviewer_id = _identity(payload.get("reviewer_id"), field="reviewer_id")
            owner_id = _identity(payload.get("owner_id"), field="owner_id")
            if store.get("owner_id") != owner_id:
                errors.append("owner identity does not match the pinned trust store")
            if reviewer_id == owner_id:
                errors.append("reviewer and owner identities must be distinct")
            issued = _timestamp(payload.get("issued_at"), field="issued_at")
            reviewed = _timestamp(payload.get("reviewed_at"), field="reviewed_at")
            coverage = _closed_keys(
                payload.get("coverage"), REVIEW_COVERAGE_KEYS, field="coverage"
            )
            for field in REVIEW_COVERAGE_KEYS - {
                "ledger_event_count", "coverage_started_at", "coverage_ended_at"
            }:
                _hex_hash(coverage.get(field), field=f"coverage.{field}")
            _positive_int(coverage.get("ledger_event_count"), field="coverage.ledger_event_count")
            coverage_start = _timestamp(
                coverage.get("coverage_started_at"), field="coverage.coverage_started_at"
            )
            coverage_end = _timestamp(
                coverage.get("coverage_ended_at"), field="coverage.coverage_ended_at"
            )
            if not coverage_start <= coverage_end <= reviewed <= issued <= trusted_now:
                errors.append("attestation chronology is invalid")
            errors.extend(_binding_matches(coverage, expected_bindings))
            if payload.get("decision") not in {"APPROVED", "REJECTED", "NEEDS_WORK"}:
                errors.append("review decision is invalid")
            method = _closed_keys(
                payload.get("review_method"), _REVIEW_METHOD_KEYS, field="review_method"
            )
            if any(method.get(field) is not True for field in _REVIEW_METHOD_KEYS):
                errors.append("review method did not recompute every required evidence class")
            conflict = _closed_keys(
                payload.get("conflict_disclosure"), _CONFLICT_KEYS, field="conflict_disclosure"
            )
            if (
                conflict.get("disclosed") is not True
                or conflict.get("independent_of_owner") is not True
                or conflict.get("financial_interest") is not False
                or not isinstance(conflict.get("details"), str)
            ):
                errors.append("reviewer independence/conflict disclosure is insufficient")
            if (
                payload.get("research_only") is not True
                or payload.get("evaluation_account_authorized") is not False
                or payload.get("live_trading_authorized") is not False
                or payload.get("order_authority") is not False
            ):
                errors.append("attestation contains unsafe authority claims")
    except (TypeError, ValueError, OSError) as exc:
        errors.append(str(exc))

    verified = bool(signature_verified and payload is not None and not errors)
    approved = bool(verified and payload.get("decision") == "APPROVED")
    return {
        "schema_version": "thesisforge_reviewer_attestation_verification_v1",
        "verifier_version": VERIFIER_VERSION,
        "verified": verified,
        "signature_verified": bool(signature_verified),
        "approved": approved,
        "decision": payload.get("decision") if payload is not None else None,
        "reviewer_id": payload.get("reviewer_id") if payload is not None else None,
        "owner_id": payload.get("owner_id") if payload is not None else None,
        "trust_store_sha256": trust_hash,
        "errors": errors,
        "independent_attestation_present": verified,
        "research_only": True,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "order_authority": False,
    }


__all__ = [
    "ATTESTATION_SCHEMA",
    "DEFAULT_TRUST_STORE",
    "REVIEW_COVERAGE_KEYS",
    "SignatureVerifier",
    "canonical_payload_bytes",
    "verify_reviewer_attestation",
]
