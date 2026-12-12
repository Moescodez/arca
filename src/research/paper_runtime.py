"""Offline, human-operated paper-research validation runtime.

This module records research observations only.  It has no networking, broker,
credential, or order-execution code.  A write-once manifest binds an exact
prospective-shadow manifest and its then-final verified hash-chain tip to the
frozen strategy, configuration, implementation, and policy identities.  Every
paper event is validated against a closed schema and durably appended to a
locked, fsync'd JSONL hash chain.

Local hash chains are tamper evident, not independently immutable.  No result
from this module grants evaluation-account, broker, live-trading, or order
authority.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import stat
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from src.research.prospective_validation import (
    SCHEMA_VERSION_V2 as SHADOW_SCHEMA_VERSION,
    _load_manifest as _load_shadow_manifest,
    _open_parent_directory_nofollow,
    _read_bounded_descriptor,
    _read_object,
    _strict_json_loads,
    _write_once,
    summarize_shadow_candidate,
    verify_shadow_ledger,
)
from src.research.reliability_evidence import canonical_sha256


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY_PATH = ROOT / "configs" / "paper_research_policy.json"
PAPER_ROOT = ROOT / "data" / "research" / "paper"
SCHEMA_VERSION = "paper_research_manifest_v1"
EVENT_SCHEMA_VERSION = "paper_research_event_v1"
POLICY_SCHEMA_VERSION = "paper_research_policy_v1"
POLICY_VERSION = "human_manual_paper_v1"
MODE = "human_manual_paper"
STAGE = "human_manual_paper"
ZERO_SHA256 = "0" * 64
MAX_LEDGER_BYTES = 20_000_000
MAX_EVENT_BYTES = 128_000
MAX_MANIFESTS = 512

_SHA256 = re.compile(r"[0-9a-f]{64}")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}")

EVENT_TYPES = (
    "registration",
    "research_decision",
    "operator_ack",
    "paper_fill",
    "mark",
    "paper_exit",
    "abstain",
    "outage",
    "risk_breach",
    "reconciliation_exception",
    "drill",
    "review",
    "anchor",
)

_COMMON_EVENT_KEYS = {
    "schema_version",
    "sequence",
    "previous_event_sha256",
    "event_id",
    "event_type",
    "ticker",
    "observed_at",
    "recorded_at",
    "manifest_sha256",
    "strategy_version",
    "stage",
    "mode",
    "research_only",
    "event_sha256",
}
_EVENT_FIELDS = {
    "registration": {"note"},
    "research_decision": {
        "trade_id", "session_date", "direction", "regime", "thesis",
        "signal_snapshot_sha256", "planned_entry", "invalidation", "target",
        "max_risk_r",
    },
    "operator_ack": {
        "trade_id", "parent_event_id", "parent_event_sha256",
        "operator_id_sha256", "accepted", "agrees_with_research",
    },
    "paper_fill": {
        "trade_id", "parent_event_id", "parent_event_sha256", "session_date",
        "direction", "regime", "price", "expected_price", "quantity",
        "multiplier", "commission", "fees", "slippage_bps",
        "source_record_sha256",
    },
    "mark": {
        "trade_id", "parent_event_id", "parent_event_sha256", "session_date",
        "price", "source_record_sha256",
    },
    "paper_exit": {
        "trade_id", "parent_event_id", "parent_event_sha256", "session_date",
        "price", "quantity", "multiplier", "commission", "fees", "realized_r",
        "exit_reason", "source_record_sha256",
    },
    "abstain": {"session_date", "reason", "signal_evaluated"},
    "outage": {"session_date", "reason", "source_name"},
    "risk_breach": {
        "trade_id", "parent_event_id", "parent_event_sha256", "breach_code",
        "limit_value", "observed_value", "action_taken",
    },
    "reconciliation_exception": {
        "trade_id", "parent_event_id", "parent_event_sha256", "exception_code",
        "expected_value", "observed_value", "resolution",
    },
    "drill": {"drill_type", "passed", "notes"},
    "review": {
        "review_scope", "trade_id", "ledger_match", "independent", "approved",
        "reviewer_id_sha256", "findings",
    },
    "anchor": {
        "anchored_chain_tip_sha256", "anchored_event_count", "anchor_medium",
        "anchor_reference_sha256", "external_anchor_verified",
    },
}

_MANIFEST_KEYS = {
    "schema_version", "stage", "mode", "ticker", "created_at",
    "observation_not_before", "registration_reason", "operator_id_sha256",
    "prior_shadow", "upstream_qualification", "strategy_version", "strategy_sha256", "strategy_identity",
    "configuration", "configuration_sha256", "implementation_identity_sha256",
    "policy", "policy_version", "policy_sha256", "research_only",
    "broker_connection", "credential_storage", "automated_execution",
    "system_order_authority", "evaluation_account_authorized",
    "live_trading_authorized", "backfill_allowed",
    "local_hash_chain_is_independently_immutable", "manifest_sha256",
}


def _hash(value: Any) -> str:
    return canonical_sha256(value)


def _timestamp(value: datetime | date | str, field: str) -> tuple[str, datetime]:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, date):
        stamp = datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    else:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    stamp = stamp.astimezone(timezone.utc).replace(microsecond=0)
    return stamp.isoformat(), stamp


def _now(
    *,
    paper_root: Path,
    testing_now: datetime | date | str | None,
) -> tuple[str, datetime]:
    if testing_now is not None:
        if paper_root.resolve() == PAPER_ROOT.resolve():
            raise ValueError("testing clock is forbidden for the production paper root")
        return _timestamp(testing_now, "_testing_now")
    return _timestamp(datetime.now(timezone.utc), "current time")


def _ticker(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not _SYMBOL.fullmatch(symbol):
        raise ValueError("ticker must be a stock or ETF symbol")
    return symbol


def _identifier(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not _IDENTIFIER.fullmatch(text):
        raise ValueError(f"{field} must contain only safe identifier characters")
    return text


def _text(value: Any, field: str, *, minimum: int = 1, maximum: int = 4000) -> str:
    text = str(value or "").strip()
    if len(text) < minimum or len(text) > maximum:
        raise ValueError(f"{field} must be {minimum}..{maximum} characters")
    return text


def _sha(value: Any, field: str) -> str:
    digest = str(value or "").strip().lower()
    if not _SHA256.fullmatch(digest):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return digest


def _number(
    value: Any,
    field: str,
    *,
    minimum: float | None = None,
    positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field} must be a finite number")
    if positive and result <= 0:
        raise ValueError(f"{field} must be positive")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field} must be at least {minimum}")
    return result


def _session_date(
    value: Any,
    observed: datetime,
    *,
    observation_not_before: datetime | None = None,
) -> str:
    try:
        session = date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError("session_date must be an ISO date") from exc
    if session > observed.date():
        raise ValueError("session_date cannot be later than observed_at")
    if observation_not_before is not None and session < observation_not_before.date():
        raise ValueError("session_date predates observation_not_before")
    return session.isoformat()


def _require_canonical_sha(value: Any, field: str) -> str:
    digest = _sha(value, field)
    if value != digest:
        raise ValueError(f"{field} must use canonical lowercase hexadecimal")
    return digest


def _operator_digest(operator_id: str) -> str:
    identity = _text(operator_id, "operator_id", minimum=3, maximum=200)
    return _hash({"namespace": "paper_operator_v1", "operator_id": identity})


def _paper_root_for_manifest(manifest_path: Path) -> Path:
    absolute = Path(os.path.abspath(Path(manifest_path).expanduser()))
    if absolute.parent.name != "manifests":
        raise ValueError("paper manifest must be stored in a manifests directory")
    return absolute.parent.parent


def _ledger_path(manifest_path: Path, manifest: Mapping[str, Any]) -> Path:
    return _paper_root_for_manifest(manifest_path) / "ledgers" / (
        f"{manifest['manifest_sha256']}.jsonl"
    )


def _validate_policy(policy: Mapping[str, Any]) -> None:
    if set(policy) != {
        "schema_version", "policy_version", "mode", "authority", "integrity",
        "lifecycle", "allowed_event_types", "disclaimer",
    }:
        raise ValueError("paper policy does not match the closed schema")
    if (
        policy.get("schema_version") != POLICY_SCHEMA_VERSION
        or policy.get("policy_version") != POLICY_VERSION
        or policy.get("mode") != MODE
        or policy.get("allowed_event_types") != list(EVENT_TYPES)
    ):
        raise ValueError("paper policy identity or event contract is invalid")
    authority = policy.get("authority")
    if not isinstance(authority, Mapping) or set(authority) != {
        "automated_execution", "broker_connection", "credential_storage",
        "evaluation_account_authorized", "live_trading_authorized", "research_only",
        "system_order_authority",
    }:
        raise ValueError("paper policy authority block is invalid")
    if authority != {
        "automated_execution": False,
        "broker_connection": False,
        "credential_storage": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
        "research_only": True,
        "system_order_authority": False,
    }:
        raise ValueError("paper policy attempts to grant unsafe authority")
    integrity = policy.get("integrity")
    if not isinstance(integrity, Mapping) or set(integrity) != {
        "backfill_allowed", "duplicate_event_ids_allowed", "future_events_allowed",
        "local_hash_chain_is_independently_immutable", "max_recording_delay_seconds",
        "symlinks_allowed",
    }:
        raise ValueError("paper policy integrity block is invalid")
    delay = integrity.get("max_recording_delay_seconds")
    if (
        integrity.get("backfill_allowed") is not False
        or integrity.get("duplicate_event_ids_allowed") is not False
        or integrity.get("future_events_allowed") is not False
        or integrity.get("local_hash_chain_is_independently_immutable") is not False
        or integrity.get("symlinks_allowed") is not False
        or isinstance(delay, bool)
        or not isinstance(delay, int)
        or not 0 <= delay <= 900
    ):
        raise ValueError("paper policy integrity constraints are unsafe")
    lifecycle = policy.get("lifecycle")
    if not isinstance(lifecycle, Mapping) or set(lifecycle) != {
        "entry_requires_human_operator_ack", "exit_requires_open_paper_position",
        "manual_fill_import_only", "one_entry_and_one_exit_per_trade",
        "registration_must_be_first",
    } or any(value is not True for value in lifecycle.values()):
        raise ValueError("paper policy lifecycle constraints are unsafe")
    _text(policy.get("disclaimer"), "policy disclaimer", minimum=40, maximum=1000)


def _load_policy(path: Path) -> dict[str, Any]:
    policy = _read_object(path)
    _validate_policy(policy)
    return policy


def _validate_manifest(manifest: Mapping[str, Any]) -> None:
    if set(manifest) != _MANIFEST_KEYS:
        raise ValueError("paper manifest does not match the closed schema")
    claimed = _require_canonical_sha(manifest.get("manifest_sha256"), "manifest_sha256")
    unhashed = dict(manifest)
    unhashed.pop("manifest_sha256")
    if claimed != _hash(unhashed):
        raise ValueError("paper manifest checksum mismatch")
    if (
        manifest.get("schema_version") != SCHEMA_VERSION
        or manifest.get("stage") != STAGE
        or manifest.get("mode") != MODE
        or manifest.get("research_only") is not True
        or manifest.get("broker_connection") is not False
        or manifest.get("credential_storage") is not False
        or manifest.get("automated_execution") is not False
        or manifest.get("system_order_authority") is not False
        or manifest.get("evaluation_account_authorized") is not False
        or manifest.get("live_trading_authorized") is not False
        or manifest.get("backfill_allowed") is not False
        or manifest.get("local_hash_chain_is_independently_immutable") is not False
    ):
        raise ValueError("paper manifest authority or mode is unsafe")
    _ticker(manifest.get("ticker"))
    _, created = _timestamp(manifest.get("created_at"), "created_at")
    not_before_text, not_before = _timestamp(
        manifest.get("observation_not_before"), "observation_not_before"
    )
    if not_before != created or not_before_text != manifest.get("created_at"):
        raise ValueError("paper observation boundary must equal registration")
    _text(manifest.get("registration_reason"), "registration_reason", minimum=20)
    _require_canonical_sha(manifest.get("operator_id_sha256"), "operator_id_sha256")
    strategy_identity = manifest.get("strategy_identity")
    if not isinstance(strategy_identity, Mapping) or set(strategy_identity) != {
        "version", "sha256", "manifest",
    }:
        raise ValueError("paper manifest strategy identity is invalid")
    identity_manifest = strategy_identity.get("manifest")
    if not isinstance(identity_manifest, Mapping):
        raise ValueError("paper strategy implementation identity is missing")
    identity_sha = _hash(identity_manifest)
    if (
        _require_canonical_sha(strategy_identity.get("sha256"), "strategy_identity.sha256") != identity_sha
        or manifest.get("strategy_sha256") != identity_sha
        or manifest.get("strategy_version") != strategy_identity.get("version")
        or manifest.get("implementation_identity_sha256") != identity_sha
        or identity_manifest.get("implementation_hashes_complete") is not True
    ):
        raise ValueError("paper strategy or implementation identity mismatch")
    configuration = manifest.get("configuration")
    if not isinstance(configuration, Mapping) or not configuration:
        raise ValueError("paper configuration is missing")
    if manifest.get("configuration_sha256") != _hash(configuration):
        raise ValueError("paper configuration checksum mismatch")
    if identity_manifest.get("configuration") != configuration:
        raise ValueError("paper configuration differs from strategy identity")
    policy = manifest.get("policy")
    if not isinstance(policy, Mapping):
        raise ValueError("paper policy is missing")
    _validate_policy(policy)
    if (
        manifest.get("policy_version") != policy.get("policy_version")
        or manifest.get("policy_sha256") != _hash(policy)
    ):
        raise ValueError("paper policy identity mismatch")
    for field in (
        "strategy_sha256", "configuration_sha256",
        "implementation_identity_sha256", "policy_sha256",
    ):
        _require_canonical_sha(manifest.get(field), field)
    prior = manifest.get("prior_shadow")
    if not isinstance(prior, Mapping) or set(prior) != {
        "schema_version", "manifest_sha256", "chain_tip_sha256", "ledger_sha256",
        "event_count",
    }:
        raise ValueError("paper manifest prior-shadow binding is invalid")
    if prior.get("schema_version") != SHADOW_SCHEMA_VERSION:
        raise ValueError("paper runtime requires a v2 prospective-shadow manifest")
    for field in ("manifest_sha256", "chain_tip_sha256", "ledger_sha256"):
        _require_canonical_sha(prior.get(field), f"prior_shadow.{field}")
    count = prior.get("event_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("prior shadow event_count must be positive")
    qualification = manifest.get("upstream_qualification")
    if not isinstance(qualification, Mapping) or set(qualification) != {
        "historically_qualified_at_registration", "closed_observation_count",
        "minimum_closed_observations", "net_expectancy_r", "source",
        "independently_verified",
    }:
        raise ValueError("paper upstream qualification block is invalid")
    closed = qualification.get("closed_observation_count")
    minimum = qualification.get("minimum_closed_observations")
    expectancy = qualification.get("net_expectancy_r")
    if (
        qualification.get("historically_qualified_at_registration") is not True
        or isinstance(closed, bool)
        or not isinstance(closed, int)
        or isinstance(minimum, bool)
        or not isinstance(minimum, int)
        or minimum < 1
        or closed < minimum
        or isinstance(expectancy, bool)
        or not isinstance(expectancy, (int, float))
        or not math.isfinite(float(expectancy))
        or float(expectancy) <= 0.0
        or qualification.get("source") != "verified_local_shadow_chain"
        or qualification.get("independently_verified") is not False
    ):
        raise ValueError("paper registration lacks qualified closed shadow evidence")


def _load_manifest(path: Path) -> dict[str, Any]:
    manifest = _read_object(path)
    _validate_manifest(manifest)
    expected_name = f"{manifest['ticker']}_{manifest['manifest_sha256']}.json"
    if Path(path).name != expected_name:
        raise ValueError("paper manifest file name does not match its identity")
    return manifest


def _ledger_payload(path: Path) -> bytes | None:
    directory_descriptor: int | None = None
    descriptor: int | None = None
    try:
        directory_descriptor, absolute = _open_parent_directory_nofollow(path, create=False)
        descriptor = os.open(
            absolute.name,
            os.O_RDONLY
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0),
            dir_fd=directory_descriptor,
        )
        payload, _ = _read_bounded_descriptor(
            descriptor,
            maximum_bytes=MAX_LEDGER_BYTES,
            label="paper research ledger",
        )
        return payload
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError("paper research ledger is unreadable") from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory_descriptor is not None:
            os.close(directory_descriptor)


def _rows_from_payload(payload: bytes | None) -> list[dict[str, Any]]:
    if payload is None:
        return []
    rows: list[dict[str, Any]] = []
    for line_number, raw in enumerate(payload.splitlines(), start=1):
        if not raw.strip():
            raise ValueError(f"blank paper ledger row at line {line_number}")
        try:
            value = _strict_json_loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"invalid paper ledger JSON at line {line_number}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"paper ledger line {line_number} must be an object")
        rows.append(value)
    return rows


def _event_payload(event: Mapping[str, Any], manifest: Mapping[str, Any], recorded_at: str) -> dict[str, Any]:
    if not isinstance(event, Mapping):
        raise TypeError("event must be a mapping")
    event_type = str(event.get("event_type") or "").strip()
    if event_type not in EVENT_TYPES:
        raise ValueError("unknown paper event type")
    allowed_input = {"event_id", "event_type", "observed_at"} | _EVENT_FIELDS[event_type]
    if set(event) != allowed_input:
        raise ValueError(f"{event_type} event does not match the closed input schema")
    event_id = _identifier(event.get("event_id"), "event_id")
    observed_text, observed = _timestamp(event.get("observed_at"), "observed_at")
    recorded_text, recorded = _timestamp(recorded_at, "recorded_at")
    not_before = _timestamp(manifest.get("observation_not_before"), "observation_not_before")[1]
    max_delay = int(manifest["policy"]["integrity"]["max_recording_delay_seconds"])
    if event_type == "registration":
        if observed != _timestamp(manifest.get("created_at"), "created_at")[1]:
            raise ValueError("registration event must equal manifest creation time")
    elif observed < not_before:
        raise ValueError("paper event predates registration; backfill is forbidden")
    if observed > recorded:
        raise ValueError("future paper events are forbidden")
    if event_type != "registration" and (recorded - observed).total_seconds() > max_delay:
        raise ValueError("paper event exceeds the maximum recording delay; backfill is forbidden")
    payload = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": event_type,
        "ticker": manifest["ticker"],
        "observed_at": observed_text,
        "recorded_at": recorded_text,
        "manifest_sha256": manifest["manifest_sha256"],
        "strategy_version": manifest["strategy_version"],
        "stage": STAGE,
        "mode": MODE,
        "research_only": True,
    }
    payload.update({key: event[key] for key in _EVENT_FIELDS[event_type]})
    for key in tuple(payload):
        if key.endswith("_sha256"):
            payload[key] = _sha(payload[key], key)
    if "session_date" in payload:
        payload["session_date"] = _session_date(
            payload["session_date"],
            observed,
            observation_not_before=not_before,
        )
    _validate_event_values(payload, manifest, observed)
    return payload


def _validate_event_values(
    row: Mapping[str, Any],
    manifest: Mapping[str, Any],
    observed: datetime,
) -> None:
    event_type = str(row["event_type"])
    if set(row) - ({"sequence", "previous_event_sha256", "event_sha256"} | _COMMON_EVENT_KEYS | _EVENT_FIELDS[event_type]):
        raise ValueError("paper event contains unknown fields")
    for key, value in row.items():
        if key.endswith("_sha256"):
            _require_canonical_sha(value, key)
    if event_type == "registration":
        _text(row.get("note"), "note", minimum=20, maximum=1000)
        return
    if "trade_id" in _EVENT_FIELDS[event_type] and row.get("trade_id") is not None:
        _identifier(row.get("trade_id"), "trade_id")
    if "session_date" in _EVENT_FIELDS[event_type]:
        canonical_session = _session_date(
            row.get("session_date"),
            observed,
            observation_not_before=_timestamp(
                manifest.get("observation_not_before"), "observation_not_before"
            )[1],
        )
        if row.get("session_date") != canonical_session:
            raise ValueError("session_date must use canonical ISO date form")
    if event_type == "research_decision":
        direction = str(row.get("direction") or "").lower()
        if direction not in {"long", "short"}:
            raise ValueError("direction must be long or short")
        _text(row.get("regime"), "regime", maximum=100)
        _text(row.get("thesis"), "thesis", minimum=20, maximum=4000)
        _sha(row.get("signal_snapshot_sha256"), "signal_snapshot_sha256")
        entry = _number(row.get("planned_entry"), "planned_entry", positive=True)
        stop = _number(row.get("invalidation"), "invalidation", positive=True)
        target = _number(row.get("target"), "target", positive=True)
        _number(row.get("max_risk_r"), "max_risk_r", positive=True)
        if not (stop < entry < target if direction == "long" else target < entry < stop):
            raise ValueError("research decision price geometry is invalid")
    elif event_type == "operator_ack":
        _sha(row.get("parent_event_sha256"), "parent_event_sha256")
        _identifier(row.get("parent_event_id"), "parent_event_id")
        if row.get("operator_id_sha256") != manifest.get("operator_id_sha256"):
            raise ValueError("operator acknowledgment identity does not match registration")
        if not isinstance(row.get("accepted"), bool) or not isinstance(row.get("agrees_with_research"), bool):
            raise ValueError("operator acknowledgment flags must be booleans")
    elif event_type == "paper_fill":
        _validate_parent(row)
        if str(row.get("direction")) not in {"long", "short"}:
            raise ValueError("paper fill direction must be long or short")
        _text(row.get("regime"), "regime", maximum=100)
        for field in ("price", "expected_price", "quantity", "multiplier"):
            _number(row.get(field), field, positive=True)
        for field in ("commission", "fees", "slippage_bps"):
            _number(row.get(field), field, minimum=0.0)
        _sha(row.get("source_record_sha256"), "source_record_sha256")
    elif event_type == "mark":
        _validate_parent(row)
        _number(row.get("price"), "price", positive=True)
        _sha(row.get("source_record_sha256"), "source_record_sha256")
    elif event_type == "paper_exit":
        _validate_parent(row)
        for field in ("price", "quantity", "multiplier"):
            _number(row.get(field), field, positive=True)
        for field in ("commission", "fees"):
            _number(row.get(field), field, minimum=0.0)
        _number(row.get("realized_r"), "realized_r")
        _text(row.get("exit_reason"), "exit_reason", maximum=500)
        _sha(row.get("source_record_sha256"), "source_record_sha256")
    elif event_type == "abstain":
        _text(row.get("reason"), "reason", maximum=1000)
        if row.get("signal_evaluated") is not True:
            raise ValueError("abstain must confirm signal_evaluated=true")
    elif event_type == "outage":
        _text(row.get("reason"), "reason", maximum=1000)
        _text(row.get("source_name"), "source_name", maximum=200)
    elif event_type == "risk_breach":
        _validate_parent(row)
        _identifier(row.get("breach_code"), "breach_code")
        _number(row.get("limit_value"), "limit_value")
        _number(row.get("observed_value"), "observed_value")
        _text(row.get("action_taken"), "action_taken", maximum=1000)
    elif event_type == "reconciliation_exception":
        _validate_parent(row)
        _identifier(row.get("exception_code"), "exception_code")
        _text(row.get("expected_value"), "expected_value", maximum=500)
        _text(row.get("observed_value"), "observed_value", maximum=500)
        _text(row.get("resolution"), "resolution", maximum=1000)
    elif event_type == "drill":
        _identifier(row.get("drill_type"), "drill_type")
        if not isinstance(row.get("passed"), bool):
            raise ValueError("drill passed must be boolean")
        _text(row.get("notes"), "notes", maximum=2000)
    elif event_type == "review":
        _identifier(row.get("review_scope"), "review_scope")
        if row.get("trade_id") is not None:
            _identifier(row.get("trade_id"), "trade_id")
        if not all(isinstance(row.get(field), bool) for field in ("ledger_match", "independent", "approved")):
            raise ValueError("review result flags must be booleans")
        if row.get("independent") is not False or row.get("approved") is not False:
            raise ValueError(
                "local review cannot claim independent approval; use a verified signed reviewer attestation"
            )
        _sha(row.get("reviewer_id_sha256"), "reviewer_id_sha256")
        _text(row.get("findings"), "findings", maximum=4000)
    elif event_type == "anchor":
        _sha(row.get("anchored_chain_tip_sha256"), "anchored_chain_tip_sha256")
        count = row.get("anchored_event_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("anchored_event_count must be a positive integer")
        if row.get("anchor_medium") not in {
            "manual_export", "write_once_storage", "independent_reviewer"
        }:
            raise ValueError("anchor_medium is not supported")
        _sha(row.get("anchor_reference_sha256"), "anchor_reference_sha256")
        if row.get("external_anchor_verified") is not False:
            raise ValueError("this runtime cannot self-verify an external anchor")


def _validate_parent(row: Mapping[str, Any]) -> None:
    _identifier(row.get("parent_event_id"), "parent_event_id")
    _sha(row.get("parent_event_sha256"), "parent_event_sha256")


def _verify_rows(manifest: Mapping[str, Any], rows: list[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    previous = ZERO_SHA256
    seen_ids: set[str] = set()
    source_hashes: set[str] = set()
    observation_sessions: set[str] = set()
    latest_session: str | None = None
    last_observed: datetime | None = None
    last_recorded: datetime | None = None
    trades: dict[str, dict[str, Any]] = {}
    if not rows:
        raise ValueError("paper ledger is missing registration")
    for position, raw in enumerate(rows, start=1):
        row = dict(raw)
        event_type = str(row.get("event_type") or "")
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type at event {position}")
        if set(row) != _COMMON_EVENT_KEYS | _EVENT_FIELDS[event_type]:
            raise ValueError(f"closed event schema mismatch at event {position}")
        claimed = str(row.pop("event_sha256", ""))
        if claimed != _hash(row):
            raise ValueError(f"event checksum mismatch at event {position}")
        row["event_sha256"] = claimed
        if row.get("sequence") != position or row.get("previous_event_sha256") != previous:
            raise ValueError(f"hash-chain sequence mismatch at event {position}")
        if row.get("schema_version") != EVENT_SCHEMA_VERSION:
            raise ValueError(f"event schema mismatch at event {position}")
        if (
            row.get("manifest_sha256") != manifest.get("manifest_sha256")
            or row.get("strategy_version") != manifest.get("strategy_version")
            or row.get("ticker") != manifest.get("ticker")
            or row.get("stage") != STAGE
            or row.get("mode") != MODE
            or row.get("research_only") is not True
        ):
            raise ValueError(f"event binding mismatch at event {position}")
        event_id = _identifier(row.get("event_id"), "event_id")
        if event_id in seen_ids:
            raise ValueError(f"duplicate event_id at event {position}")
        seen_ids.add(event_id)
        if (position == 1) != (event_type == "registration"):
            raise ValueError("registration must be the unique first event")
        observed_text, observed = _timestamp(row.get("observed_at"), "observed_at")
        recorded_text, recorded = _timestamp(row.get("recorded_at"), "recorded_at")
        if observed_text != row.get("observed_at") or recorded_text != row.get("recorded_at"):
            raise ValueError(f"non-canonical timestamp at event {position}")
        _validate_event_values(row, manifest, observed)
        if observed > recorded:
            raise ValueError(f"future timestamp at event {position}")
        max_delay = int(manifest["policy"]["integrity"]["max_recording_delay_seconds"])
        if event_type != "registration" and (recorded - observed).total_seconds() > max_delay:
            raise ValueError(f"backfilled timestamp at event {position}")
        if last_observed and observed < last_observed:
            raise ValueError(f"observed_at moved backwards at event {position}")
        if last_recorded and recorded < last_recorded:
            raise ValueError(f"recorded_at moved backwards at event {position}")
        if event_type in {"research_decision", "abstain", "outage"}:
            session = str(row["session_date"])
            if session in observation_sessions:
                raise ValueError(f"duplicate observation session at event {position}")
            if latest_session and session < latest_session:
                raise ValueError(f"session backfill at event {position}")
            observation_sessions.add(session)
            latest_session = session
        if event_type in {"paper_fill", "mark", "paper_exit"}:
            source_digest = str(row["source_record_sha256"])
            if source_digest in source_hashes:
                raise ValueError(f"duplicate source record at event {position}")
            source_hashes.add(source_digest)
        _apply_lifecycle(row, trades, position)
        if event_type == "anchor":
            if (
                row.get("anchored_chain_tip_sha256") != previous
                or row.get("anchored_event_count") != position - 1
            ):
                raise ValueError(f"anchor does not bind the prior chain tip at event {position}")
        previous = claimed
        last_observed = observed
        last_recorded = recorded
    return trades


def _apply_lifecycle(
    row: Mapping[str, Any],
    trades: dict[str, dict[str, Any]],
    position: int,
) -> None:
    event_type = str(row["event_type"])
    if event_type == "research_decision":
        trade_id = str(row["trade_id"])
        if trade_id in trades:
            raise ValueError(f"duplicate research decision for {trade_id} at event {position}")
        trades[trade_id] = {
            "status": "prepared",
            "direction": row["direction"],
            "regime": row["regime"],
            "planned_entry": float(row["planned_entry"]),
            "invalidation": float(row["invalidation"]),
            "target": float(row["target"]),
            "quantity": None,
            "multiplier": None,
            "fill_price": None,
            "entry_commission": None,
            "entry_fees": None,
            "last_event_id": row["event_id"],
            "last_event_sha256": row["event_sha256"],
        }
        return
    if event_type not in {
        "operator_ack", "paper_fill", "mark", "paper_exit", "risk_breach",
        "reconciliation_exception",
    }:
        return
    trade_id = str(row["trade_id"])
    state = trades.get(trade_id)
    if state is None:
        raise ValueError(f"orphan {event_type} for {trade_id} at event {position}")
    if row.get("parent_event_id") != state["last_event_id"] or row.get("parent_event_sha256") != state["last_event_sha256"]:
        raise ValueError(f"lifecycle parent mismatch for {trade_id} at event {position}")
    status = state["status"]
    if status in {"closed", "rejected"}:
        raise ValueError(f"event after terminal state for {trade_id} at event {position}")
    if event_type == "operator_ack":
        if status != "prepared":
            raise ValueError(f"duplicate or late operator acknowledgment at event {position}")
        status = "acknowledged" if row["accepted"] and row["agrees_with_research"] else "rejected"
    elif event_type == "paper_fill":
        if status != "acknowledged":
            raise ValueError(f"paper fill requires accepted operator acknowledgment at event {position}")
        if row["direction"] != state["direction"] or row["regime"] != state["regime"]:
            raise ValueError(f"paper fill changes frozen decision fields at event {position}")
        expected = float(row["expected_price"])
        actual = float(row["price"])
        if expected != float(state["planned_entry"]):
            raise ValueError(f"paper fill expected_price differs from frozen planned_entry at event {position}")
        stop = float(state["invalidation"])
        target = float(state["target"])
        if not (
            stop < actual < target
            if state["direction"] == "long"
            else target < actual < stop
        ):
            raise ValueError(f"paper fill is outside frozen invalidation/target bounds at event {position}")
        signed_slippage = (
            (actual - expected) / expected * 10_000.0
            if state["direction"] == "long"
            else (expected - actual) / expected * 10_000.0
        )
        if not math.isclose(
            float(row["slippage_bps"]), signed_slippage, abs_tol=1e-6
        ):
            raise ValueError(f"paper fill slippage_bps mismatch at event {position}")
        status = "open"
        state["quantity"] = float(row["quantity"])
        state["multiplier"] = float(row["multiplier"])
        state["fill_price"] = actual
        state["entry_commission"] = float(row["commission"])
        state["entry_fees"] = float(row["fees"])
    elif event_type in {"mark", "risk_breach", "reconciliation_exception"}:
        if status != "open":
            raise ValueError(f"{event_type} requires an open paper position at event {position}")
    elif event_type == "paper_exit":
        if status != "open":
            raise ValueError(f"paper exit requires an open paper position at event {position}")
        if float(row["quantity"]) != state["quantity"] or float(row["multiplier"]) != state["multiplier"]:
            raise ValueError(f"partial or mismatched paper exit at event {position}")
        risk_amount = (
            abs(float(state["fill_price"]) - float(state["invalidation"]))
            * float(state["quantity"])
            * float(state["multiplier"])
        )
        direction_sign = 1.0 if state["direction"] == "long" else -1.0
        gross = (
            direction_sign
            * (float(row["price"]) - float(state["fill_price"]))
            * float(state["quantity"])
            * float(state["multiplier"])
        )
        net = gross - float(state["entry_commission"]) - float(state["entry_fees"])
        net -= float(row["commission"]) + float(row["fees"])
        independently_derived_r = net / risk_amount
        if not math.isclose(
            float(row["realized_r"]), independently_derived_r, abs_tol=1e-6
        ):
            raise ValueError(f"paper exit realized_r mismatch at event {position}")
        status = "closed"
    state.update(
        status=status,
        last_event_id=row["event_id"],
        last_event_sha256=row["event_sha256"],
    )


def register_paper_runtime(
    shadow_manifest_path: Path,
    *,
    operator_id: str,
    registration_reason: str,
    shadow_ledger_path: Path | None = None,
    paper_root: Path = PAPER_ROOT,
    policy_path: Path = DEFAULT_POLICY_PATH,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    """Register one manual paper-research ledger from an exact shadow chain tip."""
    now_text, _ = _now(paper_root=paper_root, testing_now=_testing_now)
    reason = _text(registration_reason, "registration_reason", minimum=20)
    policy = _load_policy(policy_path)
    shadow_manifest = _load_shadow_manifest(shadow_manifest_path)
    if shadow_manifest.get("schema_version") != SHADOW_SCHEMA_VERSION:
        raise ValueError("paper runtime requires a v2 prospective-shadow manifest")
    requested_shadow_ledger = shadow_ledger_path or (
        Path(shadow_manifest_path).parent.parent
        / "ledgers"
        / f"{shadow_manifest['manifest_sha256']}.jsonl"
    )
    shadow_dir, _ = _open_parent_directory_nofollow(requested_shadow_ledger, create=False)
    try:
        fcntl.flock(shadow_dir, fcntl.LOCK_SH)
        verification = verify_shadow_ledger(
            shadow_manifest_path,
            ledger_path=requested_shadow_ledger,
        )
        if not verification.get("valid"):
            raise ValueError(f"prior shadow ledger is invalid: {verification.get('error')}")
        for field in ("chain_tip_sha256", "ledger_sha256"):
            _sha(verification.get(field), f"shadow {field}")
        if int(verification.get("event_count") or 0) < 1:
            raise ValueError("prior shadow ledger has no events")
        if shadow_manifest.get("historically_qualified_at_registration") is not True:
            raise ValueError(
                "prior shadow candidate was not historically qualified at registration"
            )
        shadow_summary = summarize_shadow_candidate(
            shadow_manifest_path,
            ledger_path=requested_shadow_ledger,
        )
        acceptance = shadow_manifest.get("shadow_acceptance_policy", {}).get(
            "acceptance_gates", {}
        )
        minimum_closed = acceptance.get("min_closed_observations")
        closed_count = shadow_summary.get("closed_observation_count")
        net_expectancy = shadow_summary.get("net_expectancy_r")
        if (
            isinstance(minimum_closed, bool)
            or not isinstance(minimum_closed, int)
            or minimum_closed < 1
            or isinstance(closed_count, bool)
            or not isinstance(closed_count, int)
            or closed_count < minimum_closed
            or isinstance(net_expectancy, bool)
            or not isinstance(net_expectancy, (int, float))
            or not math.isfinite(float(net_expectancy))
            or float(net_expectancy) <= 0.0
        ):
            raise ValueError(
                "prior shadow ledger lacks the minimum positive closed-observation evidence"
            )
        identity = shadow_manifest.get("strategy_identity")
        configuration = shadow_manifest.get("configuration")
        if not isinstance(identity, Mapping) or not isinstance(configuration, Mapping):
            raise ValueError("prior shadow manifest lacks frozen strategy identity")
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "stage": STAGE,
            "mode": MODE,
            "ticker": _ticker(shadow_manifest.get("ticker")),
            "created_at": now_text,
            "observation_not_before": now_text,
            "registration_reason": reason,
            "operator_id_sha256": _operator_digest(operator_id),
            "prior_shadow": {
                "schema_version": shadow_manifest["schema_version"],
                "manifest_sha256": shadow_manifest["manifest_sha256"],
                "chain_tip_sha256": verification["chain_tip_sha256"],
                "ledger_sha256": verification["ledger_sha256"],
                "event_count": verification["event_count"],
            },
            "upstream_qualification": {
                "historically_qualified_at_registration": True,
                "closed_observation_count": closed_count,
                "minimum_closed_observations": minimum_closed,
                "net_expectancy_r": float(net_expectancy),
                "source": "verified_local_shadow_chain",
                "independently_verified": False,
            },
            "strategy_version": shadow_manifest["strategy_version"],
            "strategy_sha256": shadow_manifest["strategy_sha256"],
            "strategy_identity": dict(identity),
            "configuration": dict(configuration),
            "configuration_sha256": shadow_manifest["configuration_sha256"],
            "implementation_identity_sha256": identity["sha256"],
            "policy": policy,
            "policy_version": policy["policy_version"],
            "policy_sha256": _hash(policy),
            "research_only": True,
            "broker_connection": False,
            "credential_storage": False,
            "automated_execution": False,
            "system_order_authority": False,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
            "backfill_allowed": False,
            "local_hash_chain_is_independently_immutable": False,
        }
        payload["manifest_sha256"] = _hash(payload)
        _validate_manifest(payload)
        manifest_path = paper_root / "manifests" / (
            f"{payload['ticker']}_{payload['manifest_sha256']}.json"
        )
        _write_once(manifest_path, payload)
    finally:
        os.close(shadow_dir)
    registration = _append_event(
        manifest_path,
        {
            "event_id": f"registration:{payload['manifest_sha256']}",
            "event_type": "registration",
            "observed_at": now_text,
            "note": "Human-manual paper research registered; no historical events imported.",
        },
        recorded_at=now_text,
    )
    return {
        "manifest": payload,
        "manifest_path": str(manifest_path),
        "ledger_path": str(_ledger_path(manifest_path, payload)),
        "registration_event": registration,
        "status": status_paper_runtime(manifest_path),
    }


def _append_event(
    manifest_path: Path,
    event: Mapping[str, Any],
    *,
    recorded_at: str,
) -> dict[str, Any]:
    manifest = _load_manifest(manifest_path)
    normalized = _event_payload(event, manifest, recorded_at)
    path = _ledger_path(manifest_path, manifest)
    directory_descriptor, absolute = _open_parent_directory_nofollow(path, create=True)
    descriptor: int | None = None
    original_size = 0
    created = False
    try:
        fcntl.flock(directory_descriptor, fcntl.LOCK_EX)
        flags = (
            os.O_RDWR | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        try:
            descriptor = os.open(absolute.name, flags, dir_fd=directory_descriptor)
        except FileNotFoundError:
            descriptor = os.open(
                absolute.name, flags | os.O_CREAT | os.O_EXCL, 0o600,
                dir_fd=directory_descriptor,
            )
            created = True
        payload, before = _read_bounded_descriptor(
            descriptor,
            maximum_bytes=MAX_LEDGER_BYTES,
            label="paper research ledger",
        )
        original_size = before.st_size
        rows = _rows_from_payload(payload)
        if rows:
            _verify_rows(manifest, rows)
        if any(row.get("event_id") == normalized["event_id"] for row in rows):
            raise ValueError("duplicate paper event_id")
        if rows:
            prior_observed = _timestamp(rows[-1]["observed_at"], "observed_at")[1]
            next_observed = _timestamp(normalized["observed_at"], "observed_at")[1]
            if next_observed < prior_observed:
                raise ValueError("paper events cannot be appended out of time order")
        sequence = len(rows) + 1
        previous = rows[-1]["event_sha256"] if rows else ZERO_SHA256
        candidate = {
            **normalized,
            "sequence": sequence,
            "previous_event_sha256": previous,
        }
        candidate["event_sha256"] = _hash(candidate)
        _verify_rows(manifest, [*rows, candidate])
        encoded = (
            json.dumps(candidate, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n"
        ).encode("utf-8")
        if len(encoded) > MAX_EVENT_BYTES or original_size + len(encoded) > MAX_LEDGER_BYTES:
            raise ValueError("paper ledger size budget exceeded")
        written = os.write(descriptor, encoded)
        if written != len(encoded):
            os.ftruncate(descriptor, original_size)
            os.fsync(descriptor)
            raise OSError("short paper ledger append was rolled back")
        os.fsync(descriptor)
        after = os.fstat(descriptor)
        if (
            not stat.S_ISREG(after.st_mode)
            or after.st_dev != before.st_dev
            or after.st_ino != before.st_ino
            or after.st_size != original_size + len(encoded)
        ):
            raise OSError("paper ledger changed during append")
        if created:
            os.fsync(directory_descriptor)
        return candidate
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory_descriptor)


def read_verified_paper_snapshot(manifest_path: Path) -> dict[str, Any]:
    """Read and verify one immutable-in-memory manifest/ledger snapshot once."""
    manifest = _load_manifest(manifest_path)
    path = _ledger_path(manifest_path, manifest)
    payload = _ledger_payload(path)
    rows = _rows_from_payload(payload)
    trades = _verify_rows(manifest, rows)
    verification = {
        "valid": True,
        "error": None,
        "event_count": len(rows),
        "ledger_sha256": hashlib.sha256(payload or b"").hexdigest(),
        "chain_tip_sha256": rows[-1]["event_sha256"],
        "tamper_evident": True,
        "independently_immutable": False,
        "external_anchor_verified": False,
        "trade_states": {trade_id: state["status"] for trade_id, state in trades.items()},
    }
    return {
        "manifest": manifest,
        "ledger_path": str(path),
        "rows": rows,
        "verification": verification,
    }


def verify_paper_ledger(manifest_path: Path) -> dict[str, Any]:
    try:
        return read_verified_paper_snapshot(manifest_path)["verification"]
    except (OSError, TypeError, ValueError) as exc:
        return {
            "valid": False,
            "error": str(exc),
            "event_count": 0,
            "ledger_sha256": None,
            "chain_tip_sha256": None,
            "tamper_evident": False,
            "independently_immutable": False,
        }


def status_paper_runtime(manifest_path: Path) -> dict[str, Any]:
    snapshot = read_verified_paper_snapshot(manifest_path)
    manifest = snapshot["manifest"]
    verification = snapshot["verification"]
    rows = snapshot["rows"]
    counts = {event_type: 0 for event_type in EVENT_TYPES}
    for row in rows:
        counts[str(row["event_type"])] += 1
    return {
        "status": "VALID_RESEARCH_ONLY" if verification["valid"] else "INVALID_FAIL_CLOSED",
        "ticker": manifest["ticker"],
        "mode": MODE,
        "manifest_sha256": manifest["manifest_sha256"],
        "prior_shadow": manifest["prior_shadow"],
        "event_counts": counts,
        "open_trade_count": sum(
            state == "open" for state in verification.get("trade_states", {}).values()
        ),
        "closed_trade_count": sum(
            state == "closed" for state in verification.get("trade_states", {}).values()
        ),
        "verification": verification,
        "authority": {
            "research_only": True,
            "broker_connection": False,
            "credential_storage": False,
            "automated_execution": False,
            "system_order_authority": False,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
        },
        "qualification_blocker": (
            "Local paper evidence is not independently immutable and cannot itself grant "
            "evaluation-account, broker, live-trading, or order authority."
        ),
    }


def audit_paper_runtime(*, paper_root: Path = PAPER_ROOT) -> dict[str, Any]:
    manifest_dir = paper_root / "manifests"
    try:
        entries = list(os.scandir(manifest_dir))
    except FileNotFoundError:
        entries = []
    if len(entries) > MAX_MANIFESTS:
        raise ValueError("paper manifest directory exceeds the audit budget")
    results: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda item: item.name):
        if not entry.name.endswith(".json"):
            continue
        if not entry.is_file(follow_symlinks=False):
            results.append({"manifest": entry.name, "status": "INVALID_FAIL_CLOSED", "error": "not a regular file"})
            continue
        try:
            results.append(status_paper_runtime(manifest_dir / entry.name))
        except (OSError, TypeError, ValueError) as exc:
            results.append({"manifest": entry.name, "status": "INVALID_FAIL_CLOSED", "error": str(exc)})
    return {
        "schema_version": "paper_research_audit_v1",
        "manifest_count": len(results),
        "valid_count": sum(item.get("status") == "VALID_RESEARCH_ONLY" for item in results),
        "invalid_count": sum(item.get("status") != "VALID_RESEARCH_ONLY" for item in results),
        "results": results,
        "research_only": True,
        "system_order_authority": False,
    }


def _record(
    manifest_path: Path,
    event: Mapping[str, Any],
    *,
    _testing_now: datetime | date | str | None,
) -> dict[str, Any]:
    paper_root = _paper_root_for_manifest(manifest_path)
    now_text, _ = _now(paper_root=paper_root, testing_now=_testing_now)
    return _append_event(manifest_path, event, recorded_at=now_text)


def _parent_fields(manifest_path: Path, trade_id: str) -> dict[str, str]:
    manifest = _load_manifest(manifest_path)
    rows = _rows_from_payload(_ledger_payload(_ledger_path(manifest_path, manifest)))
    _verify_rows(manifest, rows)
    trade = _identifier(trade_id, "trade_id")
    matches = [row for row in rows if row.get("trade_id") == trade and row.get("event_type") in {
        "research_decision", "operator_ack", "paper_fill", "mark", "risk_breach",
        "reconciliation_exception", "paper_exit",
    }]
    if not matches:
        raise ValueError("trade has no lifecycle parent")
    parent = matches[-1]
    return {
        "parent_event_id": parent["event_id"],
        "parent_event_sha256": parent["event_sha256"],
    }


def prepare_research_decision(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    session_date: str, direction: str, regime: str, thesis: str,
    signal_snapshot_sha256: str, planned_entry: float, invalidation: float,
    target: float, max_risk_r: float,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "research_decision", "observed_at": observed_at,
        "trade_id": trade_id, "session_date": session_date, "direction": direction,
        "regime": regime, "thesis": thesis, "signal_snapshot_sha256": signal_snapshot_sha256,
        "planned_entry": planned_entry, "invalidation": invalidation, "target": target,
        "max_risk_r": max_risk_r,
    }, _testing_now=_testing_now)


def acknowledge_operator(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    operator_id: str, accepted: bool, agrees_with_research: bool,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "operator_ack", "observed_at": observed_at,
        "trade_id": trade_id, **_parent_fields(manifest_path, trade_id),
        "operator_id_sha256": _operator_digest(operator_id), "accepted": accepted,
        "agrees_with_research": agrees_with_research,
    }, _testing_now=_testing_now)


def import_paper_fill(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    session_date: str, direction: str, regime: str, price: float,
    expected_price: float, quantity: float, multiplier: float = 1.0,
    commission: float = 0.0, fees: float = 0.0, slippage_bps: float = 0.0,
    source_record_sha256: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "paper_fill", "observed_at": observed_at,
        "trade_id": trade_id, **_parent_fields(manifest_path, trade_id),
        "session_date": session_date, "direction": direction, "regime": regime,
        "price": price, "expected_price": expected_price, "quantity": quantity,
        "multiplier": multiplier, "commission": commission, "fees": fees,
        "slippage_bps": slippage_bps, "source_record_sha256": source_record_sha256,
    }, _testing_now=_testing_now)


def record_mark(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    session_date: str, price: float, source_record_sha256: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "mark", "observed_at": observed_at,
        "trade_id": trade_id, **_parent_fields(manifest_path, trade_id),
        "session_date": session_date, "price": price,
        "source_record_sha256": source_record_sha256,
    }, _testing_now=_testing_now)


def record_exit(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    session_date: str, price: float, quantity: float, multiplier: float = 1.0,
    commission: float = 0.0, fees: float = 0.0, realized_r: float,
    exit_reason: str, source_record_sha256: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "paper_exit", "observed_at": observed_at,
        "trade_id": trade_id, **_parent_fields(manifest_path, trade_id),
        "session_date": session_date, "price": price, "quantity": quantity,
        "multiplier": multiplier, "commission": commission, "fees": fees,
        "realized_r": realized_r, "exit_reason": exit_reason,
        "source_record_sha256": source_record_sha256,
    }, _testing_now=_testing_now)


def record_abstention(
    manifest_path: Path, *, event_id: str, observed_at: str, session_date: str,
    reason: str, signal_evaluated: bool = True,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "abstain", "observed_at": observed_at,
        "session_date": session_date, "reason": reason,
        "signal_evaluated": signal_evaluated,
    }, _testing_now=_testing_now)


def record_outage(
    manifest_path: Path, *, event_id: str, observed_at: str, session_date: str,
    reason: str, source_name: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "outage", "observed_at": observed_at,
        "session_date": session_date, "reason": reason, "source_name": source_name,
    }, _testing_now=_testing_now)


def record_risk_breach(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    breach_code: str, limit_value: float, observed_value: float, action_taken: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "risk_breach", "observed_at": observed_at,
        "trade_id": trade_id, **_parent_fields(manifest_path, trade_id),
        "breach_code": breach_code, "limit_value": limit_value,
        "observed_value": observed_value, "action_taken": action_taken,
    }, _testing_now=_testing_now)


def record_reconciliation_exception(
    manifest_path: Path, *, event_id: str, trade_id: str, observed_at: str,
    exception_code: str, expected_value: str, observed_value: str, resolution: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "reconciliation_exception",
        "observed_at": observed_at, "trade_id": trade_id,
        **_parent_fields(manifest_path, trade_id), "exception_code": exception_code,
        "expected_value": expected_value, "observed_value": observed_value,
        "resolution": resolution,
    }, _testing_now=_testing_now)


def record_drill(
    manifest_path: Path, *, event_id: str, observed_at: str, drill_type: str,
    passed: bool, notes: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "drill", "observed_at": observed_at,
        "drill_type": drill_type, "passed": passed, "notes": notes,
    }, _testing_now=_testing_now)


def record_review(
    manifest_path: Path, *, event_id: str, observed_at: str, review_scope: str,
    trade_id: str | None, ledger_match: bool, independent: bool, approved: bool,
    reviewer_id: str, findings: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "review", "observed_at": observed_at,
        "review_scope": review_scope, "trade_id": trade_id,
        "ledger_match": ledger_match, "independent": independent, "approved": approved,
        "reviewer_id_sha256": _operator_digest(reviewer_id), "findings": findings,
    }, _testing_now=_testing_now)


def record_anchor(
    manifest_path: Path, *, event_id: str, observed_at: str, anchor_medium: str,
    anchor_reference_sha256: str,
    _testing_now: datetime | date | str | None = None,
) -> dict[str, Any]:
    verification = verify_paper_ledger(manifest_path)
    if not verification["valid"]:
        raise ValueError("cannot anchor an invalid paper ledger")
    return _record(manifest_path, {
        "event_id": event_id, "event_type": "anchor", "observed_at": observed_at,
        "anchored_chain_tip_sha256": verification["chain_tip_sha256"],
        "anchored_event_count": verification["event_count"],
        "anchor_medium": anchor_medium,
        "anchor_reference_sha256": anchor_reference_sha256,
        "external_anchor_verified": False,
    }, _testing_now=_testing_now)


# Command-shaped aliases for future CLI wiring.  They remain ordinary local
# functions and perform no network, broker, credential, or order operations.
status = status_paper_runtime
audit = audit_paper_runtime
register = register_paper_runtime
prepare = prepare_research_decision
import_fill = import_paper_fill
mark = record_mark
exit = record_exit
abstention = record_abstention
outage = record_outage
risk_breach = record_risk_breach
reconciliation_exception = record_reconciliation_exception
drill = record_drill
review = record_review
anchor = record_anchor


__all__ = [
    "SCHEMA_VERSION", "EVENT_SCHEMA_VERSION", "POLICY_VERSION", "MODE",
    "status_paper_runtime", "audit_paper_runtime", "register_paper_runtime",
    "prepare_research_decision", "acknowledge_operator", "import_paper_fill",
    "record_mark", "record_exit", "record_abstention", "record_outage",
    "record_risk_breach", "record_reconciliation_exception", "record_drill",
    "record_review", "record_anchor", "verify_paper_ledger", "status", "audit",
    "read_verified_paper_snapshot",
    "register", "prepare", "import_fill", "mark", "exit", "abstention",
    "outage", "risk_breach", "reconciliation_exception", "drill", "review",
    "anchor",
]
