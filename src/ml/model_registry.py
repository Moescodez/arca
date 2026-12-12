"""Candidate-only registry for the archived Random Forest research model.

Training may add a content-addressed candidate, but it must never change the
``production`` pointer. The old registry promoted a model from a single Sharpe
comparison; that path is retired because it bypassed the canonical reliability
and independent-review gates.

There is deliberately no implemented production-promotion operation. A future
manual implementation must verify a content-bound ``EVAL_READY`` reliability
receipt and an independently signed human approval that also binds the exact
candidate digest. Until that signed candidate-binding contract exists,
:func:`promote_candidate` always fails closed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from src.utils.atomic_json import atomic_write_json


ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "models"
REGISTRY_PATH = MODELS_DIR / "model_registry.json"
REGISTRY_SCHEMA_VERSION = "thesisforge_model_candidate_registry_v2"
PROMOTION_POLICY_VERSION = "manual_verified_reliability_and_signed_review_v1"


class PromotionNotAuthorizedError(RuntimeError):
    """Raised whenever code attempts to mutate the production model pointer."""


def _registry_path(path: Path | str | None = None) -> Path:
    return Path(path if path is not None else REGISTRY_PATH).expanduser().resolve()


def _default_registry() -> dict[str, Any]:
    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "production": None,
        "candidates": [],
        "metrics": {},
        "history": [],
        "promotion_policy": {
            "policy_version": PROMOTION_POLICY_VERSION,
            "automatic_promotion_allowed": False,
            "requires_verified_reliability_receipt": True,
            "requires_signed_independent_human_approval": True,
            "requires_candidate_digest_binding": True,
            "manual_promotion_implemented": False,
        },
    }


def _json_safe(value: Any) -> Any:
    """Return detached JSON data and reject non-finite values."""
    encoded = json.dumps(value, allow_nan=False, sort_keys=True, default=str)
    decoded = json.loads(encoded)
    pending = [decoded]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("model metrics contain a non-finite number")
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return decoded


def load_registry(*, registry_path: Path | str | None = None) -> dict[str, Any]:
    """Load the registry while preserving any pre-existing production pointer."""
    path = _registry_path(registry_path)
    if not path.exists():
        return _default_registry()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("model registry is unreadable or invalid JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("model registry must contain a JSON object")
    registry = _default_registry()
    for key in ("production", "candidates", "metrics", "history"):
        if key in raw:
            registry[key] = copy.deepcopy(raw[key])
    if registry["production"] is not None and not isinstance(registry["production"], str):
        raise ValueError("model registry production pointer must be a filename or null")
    if not isinstance(registry["candidates"], list) or not isinstance(registry["history"], list):
        raise ValueError("model registry candidates/history must be lists")
    if not isinstance(registry["metrics"], dict):
        raise ValueError("model registry metrics must be an object")
    return registry


def _save_candidate_update(
    registry: Mapping[str, Any],
    *,
    expected_production: Optional[str],
    registry_path: Path | str | None = None,
) -> None:
    """Persist a candidate update only when production is unchanged."""
    payload = _json_safe(dict(registry))
    if payload.get("production") != expected_production:
        raise PromotionNotAuthorizedError(
            "candidate registration attempted to change the production model pointer"
        )
    payload["schema_version"] = REGISTRY_SCHEMA_VERSION
    payload["promotion_policy"] = _default_registry()["promotion_policy"]
    atomic_write_json(
        _registry_path(registry_path), payload, indent=2, trailing_newline=True
    )


def register_candidate(
    model_path: Path | str,
    metrics: Mapping[str, Any],
    *,
    source: str = "manual_train",
    registry_path: Path | str | None = None,
) -> dict[str, Any]:
    """Register a research candidate without changing production state."""
    registry_file = _registry_path(registry_path)
    path = Path(model_path).expanduser().resolve()
    if path.is_symlink() or not path.is_file():
        raise ValueError("candidate model must be an existing regular file")
    if path.parent != registry_file.parent:
        raise ValueError("candidate model must be stored beside the model registry")
    safe_metrics = _json_safe(dict(metrics))
    registry = load_registry(registry_path=registry_file)
    production_before = registry.get("production")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    candidate_id = f"{path.name}:{digest}"
    entry = {
        "candidate_id": candidate_id,
        "filename": path.name,
        "model_sha256": digest,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": str(source or "unspecified"),
        "metrics": safe_metrics,
        "promotion_status": "candidate_only",
        "automatic_promotion_allowed": False,
    }
    candidates = [
        row
        for row in registry["candidates"]
        if not isinstance(row, dict) or row.get("candidate_id") != candidate_id
    ]
    candidates.append(entry)
    registry["candidates"] = candidates
    registry["metrics"][path.name] = safe_metrics
    registry["history"].append(
        {
            "event": "candidate_registered",
            "candidate_id": candidate_id,
            "recorded_at": entry["created_at"],
            "production_before": production_before,
            "production_after": production_before,
        }
    )
    registry["production"] = production_before
    _save_candidate_update(
        registry,
        expected_production=production_before,
        registry_path=registry_file,
    )
    return copy.deepcopy(entry)


def register_model(
    model_path: Path | str,
    metrics: Mapping[str, Any],
    *,
    registry_path: Path | str | None = None,
) -> bool:
    """Compatibility shim: register a candidate and always report no promotion."""
    register_candidate(
        model_path,
        metrics,
        source="legacy_register_model_compatibility",
        registry_path=registry_path,
    )
    return False


def manual_promotion_gate(
    candidate_filename: str,
    *,
    reliability_audit: Mapping[str, Any] | None,
    reviewer_verification: Mapping[str, Any] | None,
    registry_path: Path | str | None = None,
) -> dict[str, Any]:
    """Explain why manual promotion remains unavailable, without mutating state."""
    registry = load_registry(registry_path=registry_path)
    candidates = [
        row
        for row in registry["candidates"]
        if isinstance(row, Mapping) and row.get("filename") == candidate_filename
    ]
    audit = reliability_audit if isinstance(reliability_audit, Mapping) else {}
    review = reviewer_verification if isinstance(reviewer_verification, Mapping) else {}
    checks = {
        "candidate_registered": len(candidates) == 1,
        "canonical_receipt_verified": audit.get("receipt_verified") is True,
        "reliability_status_eval_ready": audit.get("status") == "EVAL_READY",
        "signed_independent_review_verified": (
            review.get("verified") is True
            and review.get("signature_verified") is True
            and review.get("approved") is True
            and review.get("independent_attestation_present") is True
        ),
        # The current reviewer-attestation schema binds strategy/reliability/
        # prospective ledgers, but not a serialized ML candidate digest.
        "signed_candidate_digest_binding": False,
        "manual_promotion_implementation_available": False,
    }
    return {
        "policy_version": PROMOTION_POLICY_VERSION,
        "candidate_filename": candidate_filename,
        "checks": checks,
        "promotion_allowed": False,
        "failure_reasons": [key for key, passed in checks.items() if not passed],
        "requires_explicit_human_action": True,
        "automatic_promotion_allowed": False,
        "production_pointer": registry.get("production"),
        "research_only": True,
    }


def promote_candidate(
    candidate_filename: str,
    *,
    reliability_audit: Mapping[str, Any] | None = None,
    reviewer_verification: Mapping[str, Any] | None = None,
    registry_path: Path | str | None = None,
) -> None:
    """Fail closed until a signed candidate-binding promotion schema exists."""
    gate = manual_promotion_gate(
        candidate_filename,
        reliability_audit=reliability_audit,
        reviewer_verification=reviewer_verification,
        registry_path=registry_path,
    )
    raise PromotionNotAuthorizedError(
        "production promotion is unavailable: " + ", ".join(gate["failure_reasons"])
    )


def get_production_model_path(
    *, registry_path: Path | str | None = None
) -> Optional[str]:
    registry_file = _registry_path(registry_path)
    production = load_registry(registry_path=registry_file).get("production")
    if not production:
        return None
    if Path(production).name != production:
        raise ValueError("production model pointer must be a filename")
    return str(registry_file.parent / production)


def list_candidates(*, registry_path: Path | str | None = None) -> list[dict[str, Any]]:
    return copy.deepcopy(load_registry(registry_path=registry_path)["candidates"])


__all__ = [
    "PROMOTION_POLICY_VERSION",
    "PromotionNotAuthorizedError",
    "get_production_model_path",
    "list_candidates",
    "load_registry",
    "manual_promotion_gate",
    "promote_candidate",
    "register_candidate",
    "register_model",
]
