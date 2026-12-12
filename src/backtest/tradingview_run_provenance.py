"""Fail-closed evidence binding for future TradingView native runs.

TradingView does not expose a compiled-executable digest.  This contract binds
the intended local source to a complete editor readback, an observed compile /
chart state, immutable UI evidence, and the resulting native export.  It does
not certify historical exports that predate such a receipt.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

SCHEMA_VERSION = "thesisforge_tradingview_native_provenance_v1"
OBSERVATION_FIELDS = (
    "strategy_title", "symbol", "timeframe", "date_from", "date_to",
    "inputs", "properties", "save_observed", "compile_observed",
    "chart_update_observed",
)


def sha256_file(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalized_source_sha256(path: Path | str) -> str:
    text = Path(path).read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _receipt_digest(receipt: Mapping[str, Any]) -> str:
    return _canonical_sha256({key: value for key, value in receipt.items() if key != "receipt_sha256"})


def _validate_observation(observation: Mapping[str, Any]) -> None:
    missing = sorted(key for key in OBSERVATION_FIELDS if key not in observation)
    extras = sorted(key for key in observation if key not in OBSERVATION_FIELDS)
    if missing or extras:
        raise ValueError(f"TradingView observation schema mismatch: missing={missing}, extras={extras}")
    if not all(observation.get(key) is True for key in (
        "save_observed", "compile_observed", "chart_update_observed"
    )):
        raise ValueError("save, compile, and chart update must each be directly observed")
    for label in ("strategy_title", "symbol", "timeframe", "date_from", "date_to"):
        value = observation[label]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be a non-empty string")
    if not isinstance(observation["inputs"], Mapping) or not isinstance(observation["properties"], Mapping):
        raise ValueError("inputs and properties must be complete mappings")
    # Ensure stable JSON can represent the exact observed settings.
    _canonical_sha256(dict(observation))


def build_run_receipt(
    *,
    intended_source: Path | str,
    editor_readback: Path | str,
    export: Path | str,
    ui_evidence: list[Path | str],
    observation: Mapping[str, Any],
    allow_newline_normalization: bool = False,
) -> dict[str, Any]:
    """Build and verify one native-run receipt from already captured evidence."""
    intended, readback, exported = map(Path, (intended_source, editor_readback, export))
    _validate_observation(observation)
    evidence_paths = [Path(path) for path in ui_evidence]
    if not evidence_paths:
        raise ValueError("at least one immutable UI evidence file is required")
    exact_match = sha256_file(intended) == sha256_file(readback)
    normalized_match = normalized_source_sha256(intended) == normalized_source_sha256(readback)
    source_match = exact_match or (allow_newline_normalization and normalized_match)
    if not source_match:
        raise ValueError("complete TradingView editor readback does not match intended source")
    canonical_observation = dict(observation)
    receipt = {
        "schema_version": SCHEMA_VERSION,
        "identity_verified": True,
        "source": {
            "intended_path": str(intended),
            "intended_sha256": sha256_file(intended),
            "editor_readback_path": str(readback),
            "editor_readback_sha256": sha256_file(readback),
            "exact_match": exact_match,
            "newline_normalized_match": normalized_match,
            "newline_normalization_allowed": allow_newline_normalization,
        },
        "tradingview_observation": canonical_observation,
        "tradingview_observation_sha256": _canonical_sha256(canonical_observation),
        "ui_evidence": [
            {"path": str(path), "sha256": sha256_file(path)} for path in evidence_paths
        ],
        "native_export": {"path": str(exported), "sha256": sha256_file(exported)},
        "historical_exports_certified": False,
        "broker_execution_enabled": False,
    }
    receipt["receipt_sha256"] = _receipt_digest(receipt)
    return receipt


def write_verified_receipt(receipt: Mapping[str, Any], path: Path | str) -> Path:
    """Persist only a receipt produced by the verified contract."""
    if not verify_receipt(receipt):
        raise ValueError("unverified TradingView provenance receipt")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(json.dumps(dict(receipt), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target


def verify_receipt(receipt: Mapping[str, Any]) -> bool:
    """Recompute every file binding before a receipt is trusted or persisted."""
    try:
        if receipt.get("schema_version") != SCHEMA_VERSION or receipt.get("identity_verified") is not True:
            return False
        expected_top_level = {
            "schema_version", "identity_verified", "source", "tradingview_observation",
            "tradingview_observation_sha256", "ui_evidence", "native_export",
            "historical_exports_certified", "broker_execution_enabled", "receipt_sha256",
        }
        if set(receipt) != expected_top_level or receipt.get("receipt_sha256") != _receipt_digest(receipt):
            return False
        if receipt.get("historical_exports_certified") is not False:
            return False
        if receipt.get("broker_execution_enabled") is not False:
            return False
        source = receipt["source"]
        intended = Path(source["intended_path"])
        readback = Path(source["editor_readback_path"])
        if sha256_file(intended) != source["intended_sha256"]:
            return False
        if sha256_file(readback) != source["editor_readback_sha256"]:
            return False
        exact = source["intended_sha256"] == source["editor_readback_sha256"]
        normalized = normalized_source_sha256(intended) == normalized_source_sha256(readback)
        if exact != source["exact_match"] or normalized != source["newline_normalized_match"]:
            return False
        if not (exact or (source["newline_normalization_allowed"] and normalized)):
            return False
        export = receipt["native_export"]
        if sha256_file(export["path"]) != export["sha256"]:
            return False
        evidence = receipt["ui_evidence"]
        if not evidence or any(sha256_file(row["path"]) != row["sha256"] for row in evidence):
            return False
        observed = receipt["tradingview_observation"]
        _validate_observation(observed)
        if receipt["tradingview_observation_sha256"] != _canonical_sha256(dict(observed)):
            return False
        return True
    except (KeyError, OSError, TypeError, ValueError):
        return False

