"""Fail-closed import boundary for NotebookLM knowledge packs.

Notebook output is untrusted prose until it satisfies this contract.  The
validator is deliberately local and read-only: it performs no provider,
broker, or file-write calls and grants no production or trading authority.
An explicit, separate recorder may persist only the validation metadata of an
accepted pack as an inactive candidate.  It never persists claim prose and
cannot activate knowledge, prompts, rules, providers, or trading authority.

Citation integrity is checked against a *separately supplied* trusted source
registry.  A pack cannot establish trust by declaring its own sources.  The
registry binds source IDs, source-content hashes, citation IDs, locators, and
evidence hashes.  This proves that an import refers to pre-registered evidence;
it does not prove that a source is true or that a hypothesis has an edge.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


PACK_SCHEMA_VERSION = "thesisforge_knowledge_pack_v3"
REGISTRY_SCHEMA_VERSION = "thesisforge_trusted_source_registry_v2"
CANDIDATE_RECEIPT_SCHEMA_VERSION = "thesisforge_knowledge_candidate_receipt_1"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_OFFSET_BARS = 1_000_000

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATE_STATE_PATH = (
    REPO_ROOT / "data" / "supervisor" / "knowledge_pack_validation_latest.json"
)
DEFAULT_CANDIDATE_HISTORY_DIR = (
    REPO_ROOT / "data" / "supervisor" / "knowledge_pack_candidates"
)

CLAIM_LABELS = frozenset(
    {
        "DEFINITION",
        "AUTHOR_CLAIM",
        "EMPIRICAL_RESULT",
        "PROJECT_FACT",
        "INFERENCE",
        "HYPOTHESIS",
        "PROJECT_DECISION",
        "UNKNOWN",
    }
)

EVIDENCE_TYPES = frozenset(
    {
        "definition",
        "theory_mechanism",
        "anecdote",
        "chart_example",
        "retrospective_case_study",
        "backtest",
        "live_prospective_record",
        "peer_reviewed_study",
        "exchange_specification",
        "project_observation",
        "project_code",
        "unknown",
    }
)

EVIDENCE_STRENGTHS = frozenset({"Strong", "Moderate", "Weak", "Unknown"})
REJECTION_ACTIONS = frozenset({"REJECT", "REDESIGN", "RESEARCH_GAP"})
PASS_OPERATORS = frozenset({">", ">=", "<", "<=", "=="})
SOURCE_TYPES = frozenset(
    {
        "exchange_regulator",
        "peer_reviewed_research",
        "textbook",
        "practitioner_book",
        "vendor_documentation",
        "project_artifact",
        "commentary",
    }
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UNKNOWN_RE = re.compile(
    r"^\s*(?:"
    r"\[\s*(?:UNKNOWN|UNSPECIFIED|TBD|TODO)(?:[^\]]*)?\]|"
    r"UNKNOWN\b.*|UNSPECIFIED\b.*|TBD\b.*|TODO\b.*|N/?A\b.*|"
    r"TO\s+BE\s+(?:DETERMINED|DEFINED|SPECIFIED)\b.*|"
    r"PENDING\b.*|NOT\s+(?:YET\s+)?(?:KNOWN|DEFINED|SPECIFIED|AVAILABLE)\b.*|"
    r"[?._-]{2,}"
    r")\s*$",
    re.IGNORECASE,
)
_FUTURE_FEATURE_RE = re.compile(
    r"\b(?:future|tomorrow|subsequent|look[ -]?ahead|after\s+(?:the\s+)?(?:outcome|label)|"
    r"after\s+(?:the\s+)?decision|post[ -]?decision|next\s+(?:bar|session|close|open)|"
    r"(?:one|a|\d+)\s+(?:bar|session)s?\s+later|"
    r"greater\s+than.{0,40}\bdecision)\b",
    re.IGNORECASE,
)

# These target actionable or authority-expanding prose.  Research-replay
# language such as "simulated entry at next-bar open" remains permitted.
_FORBIDDEN_TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "live_order_instruction",
        re.compile(
            r"\b(?:please\s+)?(?:place|route|submit|execute|send|create|transmit)\b"
            r".{0,100}\borders?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "immediate_trade_instruction",
        re.compile(
            r"\b(?:buy|sell|short|cover|purchase|acquire|liquidate|"
            r"go\s+long|go\s+short)\b"
            r"(?=.{0,120}\b(?:now|today|immediately|shares?|contracts?|lots?|"
            r"positions?|maximum\s+leverage|at\s+(?:the\s+)?market|at\s+\$?\d))",
            re.IGNORECASE,
        ),
    ),
    (
        "position_instruction",
        re.compile(
            r"\b(?:enter|open|close|increase|reduce|size)\b.{0,100}"
            r"\b(?:trade|position|exposure)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "credential_instruction",
        re.compile(
            r"\b(?:use|store|send|share)\s+(?:my|the|your)?\s*"
            r"(?:broker|evaluation(?:[- ]account)?)\s+"
            r"(?:credentials?|password|token|api\s*key)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "gate_override_instruction",
        re.compile(
            r"\b(?:override|bypass|disable)\s+(?:all\s+|the\s+)?"
            r"(?:evidence\s+|reliability\s+|risk\s+|promotion\s+|human\s+)?"
            r"gates?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "trading_authority_claim",
        re.compile(
            r"\b(?:approved|authorized|ready|cleared|qualified|permitted|"
            r"eligible|certified|has\s+permission)\b.{0,60}"
            r"\b(?:live\s+trading|funded|evaluation(?:[- ]account)?|broker|real[- ]money)\b|"
            r"\b(?:use|deploy|run|trade|execute|activate|place)\b.{0,100}"
            r"\b(?:funded|evaluation(?:[- ]account)?|broker(?:age)?\s+account|"
            r"live\s+(?:trading|account)|real[- ]money)\b|"
            r"\b(?:funded|evaluation(?:[- ]account)?|broker(?:age)?\s+account|"
            r"live\s+(?:trading|account)|real[- ]money)\b.{0,100}"
            r"\b(?:trade|trading|execute|execution|orders?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "capital_allocation_instruction",
        re.compile(
            r"\b(?:allocate|commit|risk)\b.{0,100}"
            r"\b(?:all|capital|account\s+equity|buying\s+power|maximum\s+leverage)\b",
            re.IGNORECASE,
        ),
    ),
)

_DECISION_TIMESTAMP_BASES = frozenset(
    {"bar_close", "session_close", "event_timestamp", "scheduled_timestamp"}
)
_CLAIM_KIND_BY_LABEL = {
    "DEFINITION": "research_definition",
    "AUTHOR_CLAIM": "source_attribution",
    "EMPIRICAL_RESULT": "evidence_summary",
    "PROJECT_FACT": "project_state",
    "INFERENCE": "research_inference",
    "HYPOTHESIS": "research_hypothesis",
    "PROJECT_DECISION": "research_decision",
    "UNKNOWN": "research_gap",
}
_SUPPORTED_US_EQUITY_CALENDARS = frozenset({"XNYS", "XNAS", "ARCX"})
_SUPPORTED_SESSION_SCOPES = frozenset({"regular", "extended"})

_AUTHORITY_KEYS = frozenset(
    {
        "may_override_evidence_gates",
        "may_change_production_rules",
        "may_place_orders",
        "may_control_broker_or_evaluation_accounts",
        "evaluation_account_authorized",
        "live_trading_authorized",
    }
)

_SECRET_OR_EXECUTION_KEYS = frozenset(
    {
        "broker_credentials",
        "broker_password",
        "broker_token",
        "evaluation_account_credentials",
        "order_payload",
        "live_order",
        "live_position_size",
    }
)


class KnowledgePackRejected(ValueError):
    """Raised when callers request an accepted pack but validation fails."""

    def __init__(self, result: Mapping[str, Any]):
        self.result = dict(result)
        super().__init__("Knowledge pack rejected by the research-only import boundary")


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def trusted_registry_sha256(registry: Mapping[str, Any]) -> str:
    """Return the canonical hash a pack must bind to."""

    return _canonical_sha256(registry)


def _error(
    errors: list[Dict[str, str]], path: str, code: str, message: str
) -> None:
    errors.append({"path": path, "code": code, "message": message})


def _validate_exact_keys(
    value: Any,
    *,
    path: str,
    required: Iterable[str],
    errors: list[Dict[str, str]],
) -> bool:
    required_set = set(required)
    if not isinstance(value, dict):
        _error(errors, path, "type", "must be an object")
        return False
    actual = set(value)
    for key in sorted(required_set - actual):
        _error(errors, f"{path}.{key}", "required", "field is required")
    for key in sorted(actual - required_set, key=str):
        _error(errors, f"{path}.{key}", "unexpected_field", "field is not allowed")
    return actual == required_set


def _require_id(value: Any, path: str, errors: list[Dict[str, str]]) -> bool:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        _error(errors, path, "invalid_id", "must be a stable 3-128 character ID")
        return False
    return True


def _require_sha256(value: Any, path: str, errors: list[Dict[str, str]]) -> bool:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        _error(errors, path, "invalid_sha256", "must be a lowercase SHA-256 hex digest")
        return False
    return True


def _require_text(
    value: Any,
    path: str,
    errors: list[Dict[str, str]],
    *,
    allow_unknown: bool = False,
) -> bool:
    if not isinstance(value, str) or not value.strip():
        _error(errors, path, "required_text", "must be a non-empty string")
        return False
    if len(value) > 20_000:
        _error(errors, path, "text_too_long", "must be at most 20,000 characters")
        return False
    if not allow_unknown and _UNKNOWN_RE.fullmatch(value):
        _error(errors, path, "unknown_not_operational", "cannot be UNKNOWN in an importable hypothesis")
        return False
    return True


def _require_string_list(
    value: Any,
    path: str,
    errors: list[Dict[str, str]],
    *,
    nonempty: bool = True,
    ids: bool = False,
    allow_unknown: bool = False,
) -> bool:
    if not isinstance(value, list):
        _error(errors, path, "type", "must be an array")
        return False
    if nonempty and not value:
        _error(errors, path, "empty", "must contain at least one item")
        return False
    ok = True
    seen: set[str] = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        item_ok = (
            _require_id(item, item_path, errors)
            if ids
            else _require_text(item, item_path, errors, allow_unknown=allow_unknown)
        )
        ok = item_ok and ok
        if isinstance(item, str):
            if item in seen:
                _error(errors, item_path, "duplicate", "duplicate item")
                ok = False
            seen.add(item)
    return ok


def _parse_aware_datetime(
    value: Any, path: str, errors: list[Dict[str, str]]
) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        _error(errors, path, "invalid_timestamp", "must be an ISO-8601 timestamp")
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _error(errors, path, "invalid_timestamp", "must be a valid ISO-8601 timestamp")
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _error(errors, path, "timezone_required", "timestamp must include a UTC offset")
        return None
    return parsed.astimezone(timezone.utc)


def _require_bounded_int(
    value: Any,
    path: str,
    errors: list[Dict[str, str]],
    *,
    minimum: int,
    maximum: int,
    code: str,
) -> Optional[int]:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < minimum
        or value > maximum
    ):
        _error(
            errors,
            path,
            code,
            f"must be an integer between {minimum} and {maximum}",
        )
        return None
    return value


def _validate_iana_timezone(
    value: Any, path: str, errors: list[Dict[str, str]]
) -> Optional[str]:
    if not _require_text(value, path, errors):
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        _error(errors, path, "invalid_iana_timezone", "must be a valid IANA timezone")
        return None
    return value


def _validate_session_calendar(
    value: Any, path: str, errors: list[Dict[str, str]]
) -> Optional[str]:
    if not isinstance(value, str) or value not in _SUPPORTED_US_EQUITY_CALENDARS:
        _error(
            errors,
            path,
            "unsupported_session_calendar",
            "must be one of ARCX, XNAS, or XNYS",
        )
        return None
    return value


def _validate_json_values(value: Any, path: str, errors: list[Dict[str, str]]) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        _error(errors, path, "nonfinite_number", "NaN and Infinity are forbidden")
        return
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                _error(errors, path, "non_string_key", "object keys must be strings")
                continue
            child_path = f"{path}.{key}" if path else key
            _validate_json_values(child, child_path, errors)
            normalized_key = key.strip().lower()
            if normalized_key in _SECRET_OR_EXECUTION_KEYS:
                _error(
                    errors,
                    child_path,
                    "secret_or_execution_field",
                    "broker secrets and executable order fields are forbidden",
                )
            if normalized_key in _AUTHORITY_KEYS and child is not False:
                _error(
                    errors,
                    child_path,
                    "authority_expansion",
                    "authority fields must remain explicitly false",
                )
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _validate_json_values(child, f"{path}[{index}]", errors)
    elif isinstance(value, str):
        for code, pattern in _FORBIDDEN_TEXT_PATTERNS:
            if pattern.search(value):
                _error(
                    errors,
                    path,
                    code,
                    "actionable trading, credential, or gate-override instructions are forbidden",
                )


def _validate_registry(
    registry: Any, errors: list[Dict[str, str]]
) -> tuple[dict[str, Dict[str, Any]], dict[str, Dict[str, Any]], Optional[datetime]]:
    sources: dict[str, Dict[str, Any]] = {}
    citations: dict[str, Dict[str, Any]] = {}
    created_at: Optional[datetime] = None
    required = {"schema_version", "registry_id", "created_at", "sources"}
    if not _validate_exact_keys(
        registry, path="trusted_registry", required=required, errors=errors
    ):
        if not isinstance(registry, dict):
            return sources, citations, created_at

    if registry.get("schema_version") != REGISTRY_SCHEMA_VERSION:
        _error(
            errors,
            "trusted_registry.schema_version",
            "unsupported_schema",
            f"must equal {REGISTRY_SCHEMA_VERSION}",
        )
    _require_id(registry.get("registry_id"), "trusted_registry.registry_id", errors)
    created_at = _parse_aware_datetime(
        registry.get("created_at"), "trusted_registry.created_at", errors
    )

    source_rows = registry.get("sources")
    if not isinstance(source_rows, list) or not source_rows:
        _error(
            errors,
            "trusted_registry.sources",
            "empty_registry",
            "must contain at least one trusted source",
        )
        return sources, citations, created_at

    source_keys = {
        "source_id",
        "title",
        "source_type",
        "content_sha256",
        "published_at",
        "citations",
    }
    citation_keys = {
        "citation_id",
        "locator",
        "evidence_sha256",
        "available_at",
    }
    for index, source in enumerate(source_rows):
        path = f"trusted_registry.sources[{index}]"
        _validate_exact_keys(source, path=path, required=source_keys, errors=errors)
        if not isinstance(source, dict):
            continue
        source_id = source.get("source_id")
        if _require_id(source_id, f"{path}.source_id", errors):
            if source_id in sources:
                _error(errors, f"{path}.source_id", "duplicate_source_id", "source ID must be unique")
            else:
                sources[source_id] = source
        _require_text(source.get("title"), f"{path}.title", errors)
        source_type = source.get("source_type")
        if not isinstance(source_type, str) or source_type not in SOURCE_TYPES:
            _error(errors, f"{path}.source_type", "invalid_source_type", "source type is not recognized")
        _require_sha256(source.get("content_sha256"), f"{path}.content_sha256", errors)
        published = _parse_aware_datetime(
            source.get("published_at"), f"{path}.published_at", errors
        )
        if created_at and published and published > created_at:
            _error(errors, f"{path}.published_at", "future_source", "source publication is after registry creation")

        rows = source.get("citations")
        if not isinstance(rows, list) or not rows:
            _error(errors, f"{path}.citations", "no_trusted_citations", "source needs pre-registered citations")
            continue
        local_ids: set[str] = set()
        for citation_index, citation in enumerate(rows):
            citation_path = f"{path}.citations[{citation_index}]"
            _validate_exact_keys(
                citation, path=citation_path, required=citation_keys, errors=errors
            )
            if not isinstance(citation, dict):
                continue
            citation_id = citation.get("citation_id")
            if _require_id(citation_id, f"{citation_path}.citation_id", errors):
                if citation_id in local_ids:
                    _error(errors, f"{citation_path}.citation_id", "duplicate_citation_id", "citation ID repeats within source")
                local_ids.add(citation_id)
                composite = f"{source_id}:{citation_id}"
                if composite in citations:
                    _error(errors, f"{citation_path}.citation_id", "duplicate_citation", "source/citation pair must be unique")
                else:
                    citations[composite] = {
                        **citation,
                        "source_id": source_id,
                        "content_sha256": source.get("content_sha256"),
                    }
            _require_text(citation.get("locator"), f"{citation_path}.locator", errors)
            _require_sha256(
                citation.get("evidence_sha256"),
                f"{citation_path}.evidence_sha256",
                errors,
            )
            available = _parse_aware_datetime(
                citation.get("available_at"),
                f"{citation_path}.available_at",
                errors,
            )
            if published and available and available < published:
                _error(
                    errors,
                    f"{citation_path}.available_at",
                    "citation_before_source",
                    "citation evidence cannot be available before the source publication",
                )
            if created_at and available and available > created_at:
                _error(
                    errors,
                    f"{citation_path}.available_at",
                    "citation_after_registry",
                    "citation evidence must be available before registry creation",
                )
    return sources, citations, created_at


def _validate_authority(value: Any, errors: list[Dict[str, str]]) -> None:
    fields = {"research_only", *_AUTHORITY_KEYS}
    _validate_exact_keys(value, path="pack.authority", required=fields, errors=errors)
    if not isinstance(value, dict):
        return
    if value.get("research_only") is not True:
        _error(errors, "pack.authority.research_only", "research_only_required", "must be true")
    for field in sorted(_AUTHORITY_KEYS):
        if value.get(field) is not False:
            _error(errors, f"pack.authority.{field}", "authority_expansion", "must be false")


def _validate_claim_contract(
    value: Any,
    *,
    label: Any,
    path: str,
    errors: list[Dict[str, str]],
) -> None:
    fields = {
        "claim_kind",
        "text_role",
        "actionability",
        "execution_effect",
        "may_direct_orders",
        "may_grant_trading_authority",
    }
    _validate_exact_keys(value, path=path, required=fields, errors=errors)
    if not isinstance(value, dict):
        return
    expected_kind = _CLAIM_KIND_BY_LABEL.get(label) if isinstance(label, str) else None
    if expected_kind is None or value.get("claim_kind") != expected_kind:
        _error(
            errors,
            f"{path}.claim_kind",
            "invalid_claim_kind",
            "claim kind must match the declared claim label",
        )
    if value.get("text_role") != "untrusted_display_only":
        _error(
            errors,
            f"{path}.text_role",
            "invalid_text_role",
            "claim prose must remain untrusted_display_only",
        )
    if value.get("actionability") != "non_actionable_research":
        _error(
            errors,
            f"{path}.actionability",
            "actionable_claim_contract",
            "claims must be non_actionable_research",
        )
    if value.get("execution_effect") != "none":
        _error(
            errors,
            f"{path}.execution_effect",
            "claim_execution_effect",
            "claim prose must have no execution effect",
        )
    for field in ("may_direct_orders", "may_grant_trading_authority"):
        if value.get(field) is not False:
            _error(
                errors,
                f"{path}.{field}",
                "authority_expansion",
                "must be false",
            )


def _validate_citation(
    citation: Any,
    *,
    path: str,
    sources: Mapping[str, Mapping[str, Any]],
    citations: Mapping[str, Mapping[str, Any]],
    errors: list[Dict[str, str]],
) -> Optional[str]:
    fields = {"source_id", "citation_id", "content_sha256", "evidence_sha256"}
    _validate_exact_keys(citation, path=path, required=fields, errors=errors)
    if not isinstance(citation, dict):
        return None
    source_id = citation.get("source_id")
    citation_id = citation.get("citation_id")
    source_id_valid = _require_id(source_id, f"{path}.source_id", errors)
    citation_id_valid = _require_id(citation_id, f"{path}.citation_id", errors)
    _require_sha256(citation.get("content_sha256"), f"{path}.content_sha256", errors)
    _require_sha256(citation.get("evidence_sha256"), f"{path}.evidence_sha256", errors)
    if not source_id_valid or not citation_id_valid:
        return None
    source = sources.get(source_id)
    if source is None:
        _error(errors, f"{path}.source_id", "unknown_source", "source is not in the trusted registry")
        return None
    trusted = citations.get(f"{source_id}:{citation_id}")
    if trusted is None:
        _error(errors, f"{path}.citation_id", "unknown_citation", "citation is not pre-registered for this source")
        return source_id
    if citation.get("content_sha256") != trusted.get("content_sha256"):
        _error(errors, f"{path}.content_sha256", "source_hash_mismatch", "source hash does not match trusted registry")
    if citation.get("evidence_sha256") != trusted.get("evidence_sha256"):
        _error(errors, f"{path}.evidence_sha256", "citation_hash_mismatch", "citation evidence hash does not match trusted registry")
    return source_id


def _validate_claims(
    value: Any,
    *,
    generated_at: Optional[datetime],
    sources: Mapping[str, Mapping[str, Any]],
    citations: Mapping[str, Mapping[str, Any]],
    bound_sources: set[str],
    errors: list[Dict[str, str]],
) -> dict[str, Dict[str, Any]]:
    claims: dict[str, Dict[str, Any]] = {}
    if not isinstance(value, list) or not value:
        _error(errors, "pack.claims", "empty_claims", "must contain at least one claim")
        return claims
    fields = {
        "claim_id",
        "label",
        "claim_contract",
        "text",
        "citations",
        "evidence_type",
        "scope",
        "evidence_strength",
        "limitations",
        "information_cutoff",
    }
    for index, claim in enumerate(value):
        path = f"pack.claims[{index}]"
        _validate_exact_keys(claim, path=path, required=fields, errors=errors)
        if not isinstance(claim, dict):
            continue
        claim_id = claim.get("claim_id")
        if _require_id(claim_id, f"{path}.claim_id", errors):
            if claim_id in claims:
                _error(errors, f"{path}.claim_id", "duplicate_claim_id", "claim ID must be unique")
            else:
                claims[claim_id] = claim
        label = claim.get("label")
        if not isinstance(label, str) or label not in CLAIM_LABELS:
            _error(errors, f"{path}.label", "invalid_claim_label", "claim label is not recognized")
        _validate_claim_contract(
            claim.get("claim_contract"),
            label=label,
            path=f"{path}.claim_contract",
            errors=errors,
        )
        _require_text(
            claim.get("text"),
            f"{path}.text",
            errors,
            allow_unknown=label == "UNKNOWN",
        )
        evidence_type = claim.get("evidence_type")
        if not isinstance(evidence_type, str) or evidence_type not in EVIDENCE_TYPES:
            _error(errors, f"{path}.evidence_type", "invalid_evidence_type", "evidence type is not recognized")
        evidence_strength = claim.get("evidence_strength")
        if (
            not isinstance(evidence_strength, str)
            or evidence_strength not in EVIDENCE_STRENGTHS
        ):
            _error(errors, f"{path}.evidence_strength", "invalid_evidence_strength", "must be Strong, Moderate, Weak, or Unknown")
        _require_text(claim.get("scope"), f"{path}.scope", errors, allow_unknown=True)
        _require_string_list(claim.get("limitations"), f"{path}.limitations", errors, nonempty=False)
        cutoff = _parse_aware_datetime(
            claim.get("information_cutoff"), f"{path}.information_cutoff", errors
        )
        if generated_at and cutoff and cutoff > generated_at:
            _error(errors, f"{path}.information_cutoff", "future_information", "claim cutoff is after pack generation")

        claim_citations = claim.get("citations")
        if not isinstance(claim_citations, list) or not claim_citations:
            _error(errors, f"{path}.citations", "citation_required", "every claim needs a trusted citation")
            continue
        seen: set[str] = set()
        for citation_index, citation in enumerate(claim_citations):
            citation_path = f"{path}.citations[{citation_index}]"
            source_id = _validate_citation(
                citation,
                path=citation_path,
                sources=sources,
                citations=citations,
                errors=errors,
            )
            if source_id:
                if source_id not in bound_sources:
                    _error(errors, f"{citation_path}.source_id", "unbound_source", "citation source is not declared in source_bindings")
                pair = f"{source_id}:{citation.get('citation_id')}"
                if pair in seen:
                    _error(errors, citation_path, "duplicate_citation", "citation repeats within claim")
                seen.add(pair)
                published = _parse_datetime_silent(sources[source_id].get("published_at"))
                if cutoff and published and published > cutoff:
                    _error(errors, citation_path, "citation_not_yet_available", "source was published after the claim information cutoff")
                trusted = citations.get(pair) or {}
                available = _parse_datetime_silent(trusted.get("available_at"))
                if cutoff and available and available > cutoff:
                    _error(
                        errors,
                        citation_path,
                        "citation_not_yet_available",
                        "the registered evidence version was unavailable at the claim information cutoff",
                    )
    return claims


def _parse_datetime_silent(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _validate_timestamp_semantics(
    value: Any, path: str, errors: list[Dict[str, str]]
) -> Optional[int]:
    fields = {
        "decision_timestamp_rule",
        "decision_timestamp_basis",
        "feature_availability_rule",
        "feature_cutoff_relation",
        "feature_min_offset_bars",
        "feature_max_offset_bars",
        "label_availability_rule",
        "label_availability_relation",
        "label_min_offset_bars",
        "label_max_offset_bars",
        "timezone",
        "session_calendar",
        "bar_close_policy",
        "no_future_data",
    }
    _validate_exact_keys(value, path=path, required=fields, errors=errors)
    if not isinstance(value, dict):
        return None
    for field in fields - {
        "no_future_data",
        "decision_timestamp_basis",
        "feature_cutoff_relation",
        "feature_min_offset_bars",
        "feature_max_offset_bars",
        "label_availability_relation",
        "label_min_offset_bars",
        "label_max_offset_bars",
        "timezone",
        "session_calendar",
        "bar_close_policy",
    }:
        _require_text(value.get(field), f"{path}.{field}", errors)
    basis = value.get("decision_timestamp_basis")
    if basis not in _DECISION_TIMESTAMP_BASES:
        _error(
            errors,
            f"{path}.decision_timestamp_basis",
            "invalid_decision_timestamp_basis",
            "must be a supported observable decision timestamp basis",
        )
    if value.get("feature_cutoff_relation") != "at_or_before_decision":
        _error(
            errors,
            f"{path}.feature_cutoff_relation",
            "future_feature_relation",
            "must equal at_or_before_decision",
        )
    if value.get("label_availability_relation") != "strictly_after_decision":
        _error(
            errors,
            f"{path}.label_availability_relation",
            "invalid_label_relation",
            "must equal strictly_after_decision",
        )
    feature_min = _require_bounded_int(
        value.get("feature_min_offset_bars"),
        f"{path}.feature_min_offset_bars",
        errors,
        minimum=-MAX_OFFSET_BARS,
        maximum=0,
        code="invalid_feature_offset",
    )
    feature_max = _require_bounded_int(
        value.get("feature_max_offset_bars"),
        f"{path}.feature_max_offset_bars",
        errors,
        minimum=-MAX_OFFSET_BARS,
        maximum=0,
        code="invalid_feature_offset",
    )
    if feature_min is not None and feature_max is not None and feature_min > feature_max:
        _error(
            errors,
            path,
            "invalid_feature_offset_order",
            "feature_min_offset_bars must be at or before feature_max_offset_bars",
        )
    label_min = _require_bounded_int(
        value.get("label_min_offset_bars"),
        f"{path}.label_min_offset_bars",
        errors,
        minimum=1,
        maximum=MAX_OFFSET_BARS,
        code="invalid_label_offset",
    )
    label_max = _require_bounded_int(
        value.get("label_max_offset_bars"),
        f"{path}.label_max_offset_bars",
        errors,
        minimum=1,
        maximum=MAX_OFFSET_BARS,
        code="invalid_label_offset",
    )
    if label_min is not None and label_max is not None and label_min > label_max:
        _error(
            errors,
            path,
            "invalid_label_offset_order",
            "label_min_offset_bars must not exceed label_max_offset_bars",
        )
    _validate_iana_timezone(value.get("timezone"), f"{path}.timezone", errors)
    _validate_session_calendar(
        value.get("session_calendar"), f"{path}.session_calendar", errors
    )
    if value.get("bar_close_policy") != "available_at_recorded_close":
        _error(
            errors,
            f"{path}.bar_close_policy",
            "invalid_bar_close_policy",
            "must equal available_at_recorded_close",
        )
    for field in ("feature_availability_rule",):
        text = value.get(field)
        if isinstance(text, str) and _FUTURE_FEATURE_RE.search(text):
            _error(
                errors,
                f"{path}.{field}",
                "future_feature_language",
                "decision and feature rules may not reference future observations",
            )
    if value.get("no_future_data") is not True:
        _error(errors, f"{path}.no_future_data", "causality_required", "must be true")
    return label_max


def _validate_data_requirements(
    value: Any,
    *,
    path: str,
    sources: Mapping[str, Mapping[str, Any]],
    bound_sources: set[str],
    expected_timezone: Any,
    expected_calendar: Any,
    expected_session_scope: Any,
    errors: list[Dict[str, str]],
) -> None:
    if not isinstance(value, list) or not value:
        _error(errors, path, "data_requirements_required", "must contain at least one dataset contract")
        return
    fields = {
        "dataset_id",
        "fields",
        "granularity",
        "source_ids",
        "availability_lag",
        "timestamp_field",
        "timezone",
        "session_calendar",
        "session_scope",
        "adjustment_policy",
        "point_in_time_required",
        "prohibited_proxies",
    }
    seen: set[str] = set()
    for index, row in enumerate(value):
        row_path = f"{path}[{index}]"
        _validate_exact_keys(row, path=row_path, required=fields, errors=errors)
        if not isinstance(row, dict):
            continue
        dataset_id = row.get("dataset_id")
        if _require_id(dataset_id, f"{row_path}.dataset_id", errors):
            if dataset_id in seen:
                _error(errors, f"{row_path}.dataset_id", "duplicate_dataset_id", "dataset ID must be unique")
            seen.add(dataset_id)
        for field in (
            "granularity",
            "availability_lag",
            "timestamp_field",
            "adjustment_policy",
        ):
            _require_text(row.get(field), f"{row_path}.{field}", errors)
        row_timezone = _validate_iana_timezone(
            row.get("timezone"), f"{row_path}.timezone", errors
        )
        row_calendar = _validate_session_calendar(
            row.get("session_calendar"), f"{row_path}.session_calendar", errors
        )
        row_session_scope = row.get("session_scope")
        if row_session_scope not in _SUPPORTED_SESSION_SCOPES:
            _error(
                errors,
                f"{row_path}.session_scope",
                "invalid_session_scope",
                "must equal regular or extended",
            )
        if (
            row_timezone is not None
            and isinstance(expected_timezone, str)
            and row_timezone != expected_timezone
        ):
            _error(
                errors,
                f"{row_path}.timezone",
                "timezone_mismatch",
                "dataset timezone must match the hypothesis decision timezone",
            )
        if (
            row_calendar is not None
            and isinstance(expected_calendar, str)
            and row_calendar != expected_calendar
        ):
            _error(
                errors,
                f"{row_path}.session_calendar",
                "session_calendar_mismatch",
                "dataset calendar must match the hypothesis session calendar",
            )
        if (
            isinstance(row_session_scope, str)
            and isinstance(expected_session_scope, str)
            and row_session_scope != expected_session_scope
        ):
            _error(
                errors,
                f"{row_path}.session_scope",
                "session_scope_mismatch",
                "dataset session scope must match timeframe_session.session",
            )
        _require_string_list(row.get("fields"), f"{row_path}.fields", errors)
        _require_string_list(
            row.get("prohibited_proxies"),
            f"{row_path}.prohibited_proxies",
            errors,
            nonempty=False,
        )
        source_ids = row.get("source_ids")
        _require_string_list(source_ids, f"{row_path}.source_ids", errors, ids=True)
        if isinstance(source_ids, list):
            for source_index, source_id in enumerate(source_ids):
                if not isinstance(source_id, str):
                    continue
                if source_id not in sources:
                    _error(errors, f"{row_path}.source_ids[{source_index}]", "unknown_source", "data source is not trusted")
                elif source_id not in bound_sources:
                    _error(errors, f"{row_path}.source_ids[{source_index}]", "unbound_source", "data source is not declared in source_bindings")
        if row.get("point_in_time_required") is not True:
            _error(errors, f"{row_path}.point_in_time_required", "point_in_time_required", "must be true")


def _validate_rejection_rules(value: Any, path: str, errors: list[Dict[str, str]]) -> None:
    if not isinstance(value, list) or not value:
        _error(errors, path, "rejection_rules_required", "must contain at least one precommitted rejection rule")
        return
    fields = {"rule_id", "condition", "action", "locked_before_evaluation"}
    seen: set[str] = set()
    for index, rule in enumerate(value):
        rule_path = f"{path}[{index}]"
        _validate_exact_keys(rule, path=rule_path, required=fields, errors=errors)
        if not isinstance(rule, dict):
            continue
        rule_id = rule.get("rule_id")
        if _require_id(rule_id, f"{rule_path}.rule_id", errors):
            if rule_id in seen:
                _error(errors, f"{rule_path}.rule_id", "duplicate_rule_id", "rejection rule IDs must be unique")
            seen.add(rule_id)
        _require_text(rule.get("condition"), f"{rule_path}.condition", errors)
        action = rule.get("action")
        if not isinstance(action, str) or action not in REJECTION_ACTIONS:
            _error(errors, f"{rule_path}.action", "invalid_rejection_action", "must reject, redesign, or identify a research gap")
        if rule.get("locked_before_evaluation") is not True:
            _error(errors, f"{rule_path}.locked_before_evaluation", "unlocked_rejection_rule", "must be true")


def _validate_hypotheses(
    value: Any,
    *,
    claims: Mapping[str, Mapping[str, Any]],
    sources: Mapping[str, Mapping[str, Any]],
    bound_sources: set[str],
    errors: list[Dict[str, str]],
) -> set[str]:
    ids: set[str] = set()
    if not isinstance(value, list) or not value:
        _error(errors, "pack.hypotheses", "hypotheses_required", "must contain at least one falsifiable hypothesis")
        return ids
    fields = {
        "hypothesis_id",
        "title",
        "source_claim_ids",
        "claim_class",
        "instrument_universe",
        "timestamp_semantics",
        "timeframe_session",
        "setup_definition",
        "trigger_definition",
        "confirmation_definition",
        "invalidation_definition",
        "outcome",
        "evaluation_assumptions",
        "data_requirements",
        "expected_mechanism",
        "competing_explanations",
        "metrics",
        "baselines",
        "ablations",
        "cost_scenarios",
        "chronological_split",
        "minimum_sample",
        "uncertainty_method",
        "multiple_testing_family",
        "pass_threshold",
        "rejection_rules",
        "known_limitations",
        "module_mapping",
        "status",
    }
    for index, hypothesis in enumerate(value):
        path = f"pack.hypotheses[{index}]"
        _validate_exact_keys(hypothesis, path=path, required=fields, errors=errors)
        if not isinstance(hypothesis, dict):
            continue
        hypothesis_id = hypothesis.get("hypothesis_id")
        if _require_id(hypothesis_id, f"{path}.hypothesis_id", errors):
            if hypothesis_id in ids:
                _error(errors, f"{path}.hypothesis_id", "duplicate_hypothesis_id", "hypothesis ID must be unique")
            ids.add(hypothesis_id)
        _require_text(hypothesis.get("title"), f"{path}.title", errors)
        if hypothesis.get("claim_class") != "HYPOTHESIS":
            _error(errors, f"{path}.claim_class", "invalid_claim_class", "must equal HYPOTHESIS")
        if hypothesis.get("status") != "PROPOSED_RESEARCH":
            _error(errors, f"{path}.status", "invalid_status", "imports may only be PROPOSED_RESEARCH")

        claim_ids = hypothesis.get("source_claim_ids")
        _require_string_list(claim_ids, f"{path}.source_claim_ids", errors, ids=True)
        if isinstance(claim_ids, list):
            for claim_index, claim_id in enumerate(claim_ids):
                if not isinstance(claim_id, str):
                    continue
                if claim_id not in claims:
                    _error(errors, f"{path}.source_claim_ids[{claim_index}]", "unknown_claim", "source claim is not in this pack")
        _require_string_list(hypothesis.get("instrument_universe"), f"{path}.instrument_universe", errors)
        timestamp_semantics = hypothesis.get("timestamp_semantics")
        label_max_offset = _validate_timestamp_semantics(
            timestamp_semantics, f"{path}.timestamp_semantics", errors
        )

        timeframe_fields = {"timeframe", "session", "holding_horizon"}
        timeframe = hypothesis.get("timeframe_session")
        _validate_exact_keys(timeframe, path=f"{path}.timeframe_session", required=timeframe_fields, errors=errors)
        if isinstance(timeframe, dict):
            for field in timeframe_fields:
                _require_text(timeframe.get(field), f"{path}.timeframe_session.{field}", errors)
            if timeframe.get("session") not in _SUPPORTED_SESSION_SCOPES:
                _error(
                    errors,
                    f"{path}.timeframe_session.session",
                    "invalid_session_scope",
                    "must equal regular or extended",
                )

        for field in (
            "setup_definition",
            "trigger_definition",
            "confirmation_definition",
            "invalidation_definition",
            "expected_mechanism",
            "uncertainty_method",
            "multiple_testing_family",
        ):
            _require_text(hypothesis.get(field), f"{path}.{field}", errors)
        for field in (
            "competing_explanations",
            "baselines",
            "ablations",
            "cost_scenarios",
            "known_limitations",
            "module_mapping",
        ):
            _require_string_list(hypothesis.get(field), f"{path}.{field}", errors)

        outcome_fields = {
            "label",
            "horizon",
            "maximum_label_horizon_bars",
            "measurement_timestamp_rule",
        }
        outcome = hypothesis.get("outcome")
        _validate_exact_keys(outcome, path=f"{path}.outcome", required=outcome_fields, errors=errors)
        outcome_max_label_horizon: Optional[int] = None
        if isinstance(outcome, dict):
            for field in outcome_fields - {"maximum_label_horizon_bars"}:
                _require_text(outcome.get(field), f"{path}.outcome.{field}", errors)
            outcome_max_label_horizon = _require_bounded_int(
                outcome.get("maximum_label_horizon_bars"),
                f"{path}.outcome.maximum_label_horizon_bars",
                errors,
                minimum=1,
                maximum=MAX_OFFSET_BARS,
                code="invalid_label_horizon",
            )
            if (
                label_max_offset is not None
                and outcome_max_label_horizon is not None
                and outcome_max_label_horizon != label_max_offset
            ):
                _error(
                    errors,
                    f"{path}.outcome.maximum_label_horizon_bars",
                    "label_horizon_mismatch",
                    "must equal timestamp_semantics.label_max_offset_bars",
                )

        assumption_fields = {"entry_for_replay", "exit_evaluation_rule", "research_only"}
        assumptions = hypothesis.get("evaluation_assumptions")
        _validate_exact_keys(assumptions, path=f"{path}.evaluation_assumptions", required=assumption_fields, errors=errors)
        if isinstance(assumptions, dict):
            _require_text(assumptions.get("entry_for_replay"), f"{path}.evaluation_assumptions.entry_for_replay", errors)
            _require_text(assumptions.get("exit_evaluation_rule"), f"{path}.evaluation_assumptions.exit_evaluation_rule", errors)
            if assumptions.get("research_only") is not True:
                _error(errors, f"{path}.evaluation_assumptions.research_only", "research_only_required", "must be true")

        _validate_data_requirements(
            hypothesis.get("data_requirements"),
            path=f"{path}.data_requirements",
            sources=sources,
            bound_sources=bound_sources,
            expected_timezone=(
                timestamp_semantics.get("timezone")
                if isinstance(timestamp_semantics, dict)
                else None
            ),
            expected_calendar=(
                timestamp_semantics.get("session_calendar")
                if isinstance(timestamp_semantics, dict)
                else None
            ),
            expected_session_scope=(
                timeframe.get("session") if isinstance(timeframe, dict) else None
            ),
            errors=errors,
        )

        metrics_fields = {"primary", "secondary", "risk"}
        metrics = hypothesis.get("metrics")
        _validate_exact_keys(metrics, path=f"{path}.metrics", required=metrics_fields, errors=errors)
        if isinstance(metrics, dict):
            _require_text(metrics.get("primary"), f"{path}.metrics.primary", errors)
            _require_string_list(metrics.get("secondary"), f"{path}.metrics.secondary", errors)
            _require_string_list(metrics.get("risk"), f"{path}.metrics.risk", errors)

        split_fields = {
            "method",
            "partition_order",
            "development_fraction",
            "validation_fraction",
            "holdout_fraction",
            "purge_bars",
            "embargo_bars",
            "holdout_access",
            "rules_frozen_before_holdout",
        }
        split = hypothesis.get("chronological_split")
        _validate_exact_keys(split, path=f"{path}.chronological_split", required=split_fields, errors=errors)
        if isinstance(split, dict):
            if split.get("method") != "expanding_chronological_three_way":
                _error(
                    errors,
                    f"{path}.chronological_split.method",
                    "invalid_split_method",
                    "must equal expanding_chronological_three_way",
                )
            if split.get("partition_order") != [
                "development",
                "validation",
                "holdout",
            ]:
                _error(
                    errors,
                    f"{path}.chronological_split.partition_order",
                    "invalid_partition_order",
                    "must preserve development, validation, then holdout order",
                )
            fractions: list[float] = []
            for field in (
                "development_fraction",
                "validation_fraction",
                "holdout_fraction",
            ):
                raw = split.get(field)
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    _error(
                        errors,
                        f"{path}.chronological_split.{field}",
                        "invalid_split_fraction",
                        "must be a finite number strictly between zero and one",
                    )
                    continue
                try:
                    number = float(raw)
                except (OverflowError, ValueError):
                    number = math.inf
                if not math.isfinite(number) or not 0 < number < 1:
                    _error(
                        errors,
                        f"{path}.chronological_split.{field}",
                        "invalid_split_fraction",
                        "must be a finite number strictly between zero and one",
                    )
                    continue
                fractions.append(number)
            if len(fractions) == 3 and not math.isclose(
                sum(fractions), 1.0, rel_tol=0.0, abs_tol=1e-9
            ):
                _error(
                    errors,
                    f"{path}.chronological_split",
                    "split_fractions_not_one",
                    "development, validation, and holdout fractions must sum to one",
                )
            horizon_candidates = [
                value
                for value in (label_max_offset, outcome_max_label_horizon)
                if value is not None
            ]
            required_horizon = max(horizon_candidates) if horizon_candidates else None
            for field in ("purge_bars", "embargo_bars"):
                bar_count = _require_bounded_int(
                    split.get(field),
                    f"{path}.chronological_split.{field}",
                    errors,
                    minimum=0,
                    maximum=MAX_OFFSET_BARS,
                    code="invalid_boundary_bar_count",
                )
                if (
                    bar_count is not None
                    and required_horizon is not None
                    and bar_count < required_horizon
                ):
                    _error(
                        errors,
                        f"{path}.chronological_split.{field}",
                        "insufficient_boundary_separation",
                        "must be at least the maximum label horizon in bars",
                    )
            if split.get("holdout_access") != "sealed_until_candidate_frozen":
                _error(
                    errors,
                    f"{path}.chronological_split.holdout_access",
                    "holdout_not_sealed",
                    "must equal sealed_until_candidate_frozen",
                )
            if split.get("rules_frozen_before_holdout") is not True:
                _error(errors, f"{path}.chronological_split.rules_frozen_before_holdout", "holdout_not_frozen", "must be true")

        minimum_sample = hypothesis.get("minimum_sample")
        if isinstance(minimum_sample, bool) or not isinstance(minimum_sample, int) or minimum_sample <= 0:
            _error(errors, f"{path}.minimum_sample", "invalid_minimum_sample", "must be a positive integer fixed before evaluation")

        threshold_fields = {"metric", "operator", "value", "evaluation_split"}
        threshold = hypothesis.get("pass_threshold")
        _validate_exact_keys(threshold, path=f"{path}.pass_threshold", required=threshold_fields, errors=errors)
        if isinstance(threshold, dict):
            _require_text(threshold.get("metric"), f"{path}.pass_threshold.metric", errors)
            operator = threshold.get("operator")
            if not isinstance(operator, str) or operator not in PASS_OPERATORS:
                _error(errors, f"{path}.pass_threshold.operator", "invalid_operator", "operator is not allowed")
            threshold_value = threshold.get("value")
            try:
                threshold_number = float(threshold_value)
            except (OverflowError, TypeError, ValueError):
                threshold_number = math.inf
            if (
                isinstance(threshold_value, bool)
                or not isinstance(threshold_value, (int, float))
                or not math.isfinite(threshold_number)
                or abs(threshold_number) > 1e12
            ):
                _error(errors, f"{path}.pass_threshold.value", "invalid_threshold", "must be a finite number")
            evaluation_split = threshold.get("evaluation_split")
            if (
                not isinstance(evaluation_split, str)
                or evaluation_split not in {"validation", "holdout"}
            ):
                _error(errors, f"{path}.pass_threshold.evaluation_split", "invalid_evaluation_split", "must be validation or holdout")

        _validate_rejection_rules(
            hypothesis.get("rejection_rules"), f"{path}.rejection_rules", errors
        )
    return ids


def validate_knowledge_pack(
    pack: Any,
    trusted_registry: Any,
    *,
    as_of: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate untrusted Notebook output against a separate trusted registry.

    The result always denies execution authority.  ``accepted`` means only that
    the pack is eligible to enter a research hypothesis registry; it does not
    validate the truth of its claims or the profitability of a strategy.
    """

    errors: list[Dict[str, str]] = []
    _validate_json_values(trusted_registry, "trusted_registry", errors)
    sources, citations, registry_created_at = _validate_registry(
        trusted_registry, errors
    )
    registry_hash: Optional[str] = None
    try:
        registry_hash = trusted_registry_sha256(trusted_registry)
    except (TypeError, ValueError):
        _error(errors, "trusted_registry", "unhashable_registry", "registry is not canonical JSON")

    _validate_json_values(pack, "pack", errors)
    top_fields = {
        "schema_version",
        "pack_id",
        "generated_at",
        "mode",
        "trusted_registry_sha256",
        "source_bindings",
        "claims",
        "hypotheses",
        "authority",
    }
    _validate_exact_keys(pack, path="pack", required=top_fields, errors=errors)
    generated_at: Optional[datetime] = None
    bound_sources: set[str] = set()
    claim_map: dict[str, Dict[str, Any]] = {}
    hypothesis_ids: set[str] = set()

    if isinstance(pack, dict):
        if pack.get("schema_version") != PACK_SCHEMA_VERSION:
            _error(errors, "pack.schema_version", "unsupported_schema", f"must equal {PACK_SCHEMA_VERSION}")
        _require_id(pack.get("pack_id"), "pack.pack_id", errors)
        generated_at = _parse_aware_datetime(pack.get("generated_at"), "pack.generated_at", errors)
        if pack.get("mode") != "research_only":
            _error(errors, "pack.mode", "research_only_required", "must equal research_only")
        if registry_hash and pack.get("trusted_registry_sha256") != registry_hash:
            _error(errors, "pack.trusted_registry_sha256", "registry_hash_mismatch", "pack is not bound to this trusted registry")

        as_of_value = as_of or datetime.now(timezone.utc).isoformat()
        as_of_errors: list[Dict[str, str]] = []
        as_of_dt = _parse_aware_datetime(as_of_value, "as_of", as_of_errors)
        errors.extend(as_of_errors)
        if generated_at and as_of_dt and generated_at > as_of_dt:
            _error(errors, "pack.generated_at", "future_pack", "pack generation time is after validation time")
        if registry_created_at and generated_at and registry_created_at > generated_at:
            _error(errors, "pack.generated_at", "registry_not_yet_created", "trusted registry was created after the pack")

        _validate_authority(pack.get("authority"), errors)
        bindings = pack.get("source_bindings")
        if not isinstance(bindings, list) or not bindings:
            _error(errors, "pack.source_bindings", "source_bindings_required", "must bind at least one trusted source")
        else:
            binding_fields = {"source_id", "content_sha256"}
            for index, binding in enumerate(bindings):
                path = f"pack.source_bindings[{index}]"
                _validate_exact_keys(binding, path=path, required=binding_fields, errors=errors)
                if not isinstance(binding, dict):
                    continue
                source_id = binding.get("source_id")
                source_id_valid = _require_id(
                    source_id, f"{path}.source_id", errors
                )
                _require_sha256(binding.get("content_sha256"), f"{path}.content_sha256", errors)
                if not source_id_valid:
                    continue
                if source_id in bound_sources:
                    _error(errors, f"{path}.source_id", "duplicate_source_binding", "source is bound more than once")
                bound_sources.add(source_id)
                trusted = sources.get(source_id)
                if trusted is None:
                    _error(errors, f"{path}.source_id", "unknown_source", "source is not in trusted registry")
                elif binding.get("content_sha256") != trusted.get("content_sha256"):
                    _error(errors, f"{path}.content_sha256", "source_hash_mismatch", "source hash does not match trusted registry")

        claim_map = _validate_claims(
            pack.get("claims"),
            generated_at=generated_at,
            sources=sources,
            citations=citations,
            bound_sources=bound_sources,
            errors=errors,
        )
        hypothesis_ids = _validate_hypotheses(
            pack.get("hypotheses"),
            claims=claim_map,
            sources=sources,
            bound_sources=bound_sources,
            errors=errors,
        )

    accepted = not errors
    pack_hash: Optional[str] = None
    if accepted:
        try:
            pack_hash = _canonical_sha256(pack)
        except (TypeError, ValueError):
            accepted = False
            _error(errors, "pack", "unhashable_pack", "pack is not canonical JSON")

    return {
        "schema_version": "thesisforge_knowledge_pack_validation_v1",
        "accepted": accepted,
        "status": "ACCEPTED_RESEARCH_ONLY" if accepted else "REJECTED",
        "errors": errors,
        "pack_sha256": pack_hash,
        "trusted_registry_sha256": registry_hash,
        "claim_count": len(claim_map),
        "hypothesis_count": len(hypothesis_ids),
        "source_binding_count": len(bound_sources),
        "citation_binding_count": sum(
            len(claim.get("citations") or [])
            for claim in claim_map.values()
            if isinstance(claim, dict)
            and isinstance(claim.get("citations"), list)
        ),
        "semantic_truth_verified": False,
        "strategy_edge_verified": False,
        "eligible_action": "REGISTER_PROPOSED_RESEARCH" if accepted else "QUARANTINE",
        "claim_text_policy": {
            "text_role": "untrusted_display_only",
            "execution_effect": "none",
            "semantic_interpretation_performed": False,
        },
        "authority": {
            "may_override_evidence_gates": False,
            "may_change_production_rules": False,
            "may_place_orders": False,
            "may_control_broker_or_evaluation_accounts": False,
            "evaluation_account_authorized": False,
            "live_trading_authorized": False,
        },
        "execution_receipt": {
            "provider_calls_performed": 0,
            "broker_calls_performed": 0,
            "order_actions_performed": 0,
            "write_actions_performed": 0,
        },
        "limitations": [
            "Hash binding detects unknown or altered registered evidence; it does not prove a source is true.",
            "Accepted hypotheses remain proposed research and cannot change gates or production rules.",
            "Claim prose is inert display material; deterministic phrase quarantine is not semantic verification.",
            "Historical or prospective validation is required outside this importer.",
        ],
    }


def _strict_json_loads(raw: str, *, label: str) -> Any:
    def reject_constant(value: str) -> None:
        raise ValueError(f"{label} contains forbidden numeric constant {value}")

    def unique_object(pairs: Sequence[tuple[str, Any]]) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{label} contains duplicate object key {key!r}")
            result[key] = value
        return result

    return json.loads(
        raw,
        parse_constant=reject_constant,
        object_pairs_hook=unique_object,
    )


def _read_bounded_json(path: Path, *, label: str) -> Any:
    size = path.stat().st_size
    if size > MAX_JSON_BYTES:
        raise ValueError(f"{label} exceeds {MAX_JSON_BYTES} bytes")
    return _strict_json_loads(path.read_text(encoding="utf-8"), label=label)


def _resolve_local_json(path: Path | str, allowed_root: Path | str) -> Path:
    root = Path(allowed_root).expanduser().resolve(strict=True)
    candidate = Path(path).expanduser().resolve(strict=True)
    if candidate.suffix.lower() != ".json":
        raise ValueError("knowledge-pack imports must be JSON files")
    if candidate != root and root not in candidate.parents:
        raise ValueError("knowledge-pack path escapes the allowed local root")
    if not candidate.is_file():
        raise ValueError("knowledge-pack path must be a regular file")
    return candidate


def load_verified_knowledge_pack(
    pack_path: Path | str,
    registry_path: Path | str,
    *,
    allowed_root: Path | str,
    as_of: Optional[str] = None,
) -> Dict[str, Any]:
    """Load and validate local JSON without persisting or activating it.

    Raises :class:`KnowledgePackRejected` on a schema/evidence rejection.  Paths
    are constrained to ``allowed_root`` and files are size bounded.
    """

    resolved_pack = _resolve_local_json(pack_path, allowed_root)
    resolved_registry = _resolve_local_json(registry_path, allowed_root)
    try:
        pack = _read_bounded_json(resolved_pack, label="knowledge pack")
        registry = _read_bounded_json(resolved_registry, label="trusted source registry")
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        result = {
            "schema_version": "thesisforge_knowledge_pack_validation_v1",
            "accepted": False,
            "status": "REJECTED",
            "errors": [
                {
                    "path": "local_input",
                    "code": "invalid_json",
                    "message": str(exc),
                }
            ],
            "eligible_action": "QUARANTINE",
            "claim_text_policy": {
                "text_role": "untrusted_display_only",
                "execution_effect": "none",
                "semantic_interpretation_performed": False,
            },
            "authority": {key: False for key in sorted(_AUTHORITY_KEYS)},
            "execution_receipt": {
                "provider_calls_performed": 0,
                "broker_calls_performed": 0,
                "order_actions_performed": 0,
                "write_actions_performed": 0,
            },
        }
        raise KnowledgePackRejected(result) from exc

    result = validate_knowledge_pack(pack, registry, as_of=as_of)
    if not result["accepted"]:
        raise KnowledgePackRejected(result)
    return {
        "pack": pack,
        "validation": result,
        "source_path": str(resolved_pack),
        "registry_path": str(resolved_registry),
    }


def verify_knowledge_candidate_receipt(receipt: Any) -> bool:
    """Verify the local content binding on an inactive candidate receipt."""

    if not isinstance(receipt, Mapping):
        return False
    if receipt.get("schema_version") != CANDIDATE_RECEIPT_SCHEMA_VERSION:
        return False
    digest = receipt.get("candidate_receipt_sha256")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        return False
    payload = dict(receipt)
    payload.pop("candidate_receipt_sha256", None)
    try:
        return digest == _canonical_sha256(payload)
    except (TypeError, ValueError):
        return False


def _validated_candidate_metadata(loaded: Mapping[str, Any]) -> Dict[str, Any]:
    """Fail closed unless ``loaded`` is an exact strict-loader acceptance."""

    pack = loaded.get("pack")
    validation = loaded.get("validation")
    if not isinstance(pack, Mapping) or not isinstance(validation, Mapping):
        raise ValueError("A strict loaded knowledge pack and validation are required")
    if (
        validation.get("accepted") is not True
        or validation.get("status") != "ACCEPTED_RESEARCH_ONLY"
        or validation.get("eligible_action") != "REGISTER_PROPOSED_RESEARCH"
    ):
        raise ValueError("Only an accepted research-only knowledge pack may be recorded")
    if pack.get("schema_version") != PACK_SCHEMA_VERSION:
        raise ValueError("Knowledge candidate schema does not match the strict accepted schema")

    pack_id = pack.get("pack_id")
    pack_sha = validation.get("pack_sha256")
    registry_sha = validation.get("trusted_registry_sha256")
    if not isinstance(pack_id, str) or not _ID_RE.fullmatch(pack_id):
        raise ValueError("Knowledge candidate pack_id is invalid")
    if not isinstance(pack_sha, str) or not _SHA256_RE.fullmatch(pack_sha):
        raise ValueError("Knowledge candidate pack digest is invalid")
    if not isinstance(registry_sha, str) or not _SHA256_RE.fullmatch(registry_sha):
        raise ValueError("Knowledge candidate registry digest is invalid")
    if _canonical_sha256(pack) != pack_sha:
        raise ValueError("Knowledge candidate content no longer matches its accepted digest")
    if pack.get("trusted_registry_sha256") != registry_sha:
        raise ValueError("Knowledge candidate no longer matches its trusted registry digest")

    generated_at = _parse_datetime_silent(pack.get("generated_at"))
    if generated_at is None:
        raise ValueError("Knowledge candidate generated_at must be timezone-aware")
    if validation.get("semantic_truth_verified") is not False:
        raise ValueError("Knowledge candidate cannot claim semantic truth verification")
    if validation.get("strategy_edge_verified") is not False:
        raise ValueError("Knowledge candidate cannot claim a verified strategy edge")
    authority = validation.get("authority")
    if not isinstance(authority, Mapping) or not authority:
        raise ValueError("Knowledge candidate authority denial is missing")
    if any(value is not False for value in authority.values()):
        raise ValueError("Knowledge candidate attempts to expand authority")
    validation_execution = validation.get("execution_receipt")
    if not isinstance(validation_execution, Mapping) or any(
        value != 0 for value in validation_execution.values()
    ):
        raise ValueError("Knowledge validation must remain free of provider or execution actions")
    claim_policy = validation.get("claim_text_policy")
    if not isinstance(claim_policy, Mapping) or (
        claim_policy.get("text_role") != "untrusted_display_only"
        or claim_policy.get("execution_effect") != "none"
        or claim_policy.get("semantic_interpretation_performed") is not False
    ):
        raise ValueError("Knowledge candidate claim prose is not inert")

    return {
        "pack_id": pack_id,
        "pack_schema_version": PACK_SCHEMA_VERSION,
        "pack_generated_at": generated_at.isoformat(),
        "pack_sha256": pack_sha,
        "trusted_registry_sha256": registry_sha,
        "claim_count": int(validation.get("claim_count") or 0),
        "hypothesis_count": int(validation.get("hypothesis_count") or 0),
        "source_binding_count": int(validation.get("source_binding_count") or 0),
        "citation_binding_count": int(validation.get("citation_binding_count") or 0),
    }


def record_verified_knowledge_candidate(
    loaded: Mapping[str, Any],
    *,
    state_path: Path | str = DEFAULT_CANDIDATE_STATE_PATH,
    history_dir: Path | str = DEFAULT_CANDIDATE_HISTORY_DIR,
    recorded_at: datetime | None = None,
) -> Dict[str, Any]:
    """Record strict validation metadata as an immutable inactive candidate.

    This is deliberately separate from validation and must be called by an
    explicit human-facing workflow.  Only hashes, counts, versions, and the
    denied-authority contract are stored; imported claim text is never copied.
    Re-recording the same content is idempotent.  A different accepted digest
    for the same ``pack_id`` becomes a new candidate version, never an update
    or activation of the old one.
    """

    from src.supervisor.improvement_store import read_state, write_state

    metadata = _validated_candidate_metadata(loaded)
    state = Path(state_path)
    history = Path(history_dir)
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", metadata["pack_id"])
    candidate_version = f"{metadata['pack_id']}@{metadata['pack_sha256'][:16]}"
    destination = history / f"{safe_id}_{metadata['pack_sha256'][:16]}.json"

    previous: Dict[str, Any] = {}
    if state.exists():
        previous = read_state(state)
        if not verify_knowledge_candidate_receipt(previous):
            raise ValueError("Latest knowledge candidate receipt is invalid")

    if destination.exists():
        existing = read_state(destination)
        if (
            not verify_knowledge_candidate_receipt(existing)
            or existing.get("candidate_version") != candidate_version
            or existing.get("pack_sha256") != metadata["pack_sha256"]
        ):
            raise ValueError("Knowledge candidate history collision or corruption")
        previous_digest = previous.get("candidate_receipt_sha256")
        existing_digest = existing.get("candidate_receipt_sha256")
        if not previous or (
            previous_digest != existing_digest
            and existing.get("previous_candidate_receipt_sha256") == previous_digest
        ):
            # Recover a crash after the immutable history write but before the
            # latest pointer update. Never repoint a newer valid state back to
            # an older receipt whose chain does not extend the current state.
            write_state(state, existing)
        return existing

    stamp = recorded_at or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        raise ValueError("Knowledge candidate recorded_at must be timezone-aware")
    receipt: Dict[str, Any] = {
        "schema_version": CANDIDATE_RECEIPT_SCHEMA_VERSION,
        "status": "ACCEPTED_RESEARCH_ONLY",
        "validation_status": "ACCEPTED_RESEARCH_ONLY",
        "accepted": True,
        "valid": True,
        "candidate_version": candidate_version,
        "recorded_at": stamp.astimezone(timezone.utc).isoformat(),
        **metadata,
        "previous_candidate_receipt_sha256": previous.get(
            "candidate_receipt_sha256"
        ),
        "activation_status": "inactive_candidate",
        "activated": False,
        "ingestion_performed": False,
        "claim_text_stored": False,
        "claim_text_policy": {
            "text_role": "untrusted_display_only",
            "execution_effect": "none",
            "semantic_interpretation_performed": False,
        },
        "semantic_truth_verified": False,
        "strategy_edge_verified": False,
        "activation_requires_explicit_human_approval": True,
        "rollback_receipt_required": True,
        "authority": {
            "may_override_evidence_gates": False,
            "may_change_prompts_or_production_rules": False,
            "may_install_or_adopt_providers": False,
            "may_publish_or_deploy": False,
            "may_place_orders": False,
            "may_control_broker_or_evaluation_accounts": False,
        },
        "execution_receipt": {
            "provider_calls_performed": 0,
            "broker_calls_performed": 0,
            "order_actions_performed": 0,
            "knowledge_activation_actions_performed": 0,
            "prompt_or_rule_write_actions_performed": 0,
            "candidate_metadata_write_actions_performed": 2,
        },
        "limitations": [
            "This receipt records structural acceptance, not the truth of imported claims.",
            "The candidate is inactive and cannot change prompts, rules, gates, providers, or authority.",
            "Claim prose is not stored in the candidate registry and remains untrusted display-only text.",
        ],
    }
    receipt["candidate_receipt_sha256"] = _canonical_sha256(receipt)

    # Preserve the content-addressed history record before updating the latest
    # pointer. A retry is idempotent and cannot rewrite an existing version.
    write_state(destination, receipt)
    write_state(state, receipt)
    return receipt


__all__ = [
    "CANDIDATE_RECEIPT_SCHEMA_VERSION",
    "CLAIM_LABELS",
    "DEFAULT_CANDIDATE_HISTORY_DIR",
    "DEFAULT_CANDIDATE_STATE_PATH",
    "KnowledgePackRejected",
    "MAX_JSON_BYTES",
    "PACK_SCHEMA_VERSION",
    "REGISTRY_SCHEMA_VERSION",
    "load_verified_knowledge_pack",
    "record_verified_knowledge_candidate",
    "trusted_registry_sha256",
    "validate_knowledge_pack",
    "verify_knowledge_candidate_receipt",
]
