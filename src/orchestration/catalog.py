"""Validated loader for the 102-role ThesisForge organization."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .models import (
    AgentRole,
    CatalogValidationError,
    RateLimitPolicy,
    RetryPolicy,
    RuntimePolicy,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG_PATH = REPO_ROOT / "configs" / "agent_catalog.json"
EXPECTED_ROLE_COUNT = 102
HARD_MAX_CONCURRENCY = 4
NEXUS_ROLE_ID = "nexus_vp"
IMPROVEMENT_ROLE_ID = "continuous_improvement_steward"

_ROLE_ID = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_FORBIDDEN_TOOL_FRAGMENTS = (
    "broker",
    "credential",
    "secret",
    "password",
    "place_order",
    "route_order",
    "execute_order",
    "live_trade",
    "evaluation_account",
)
_REQUIRED_FALSE_AUTHORITY = {
    "may_change_strategy_rules",
    "may_override_evidence_gates",
    "may_publish_or_deploy",
    "may_request_or_store_credentials",
    "may_place_or_route_orders",
    "may_control_broker_or_evaluation_accounts",
}


@dataclass(frozen=True)
class AgentCatalog:
    schema_version: str
    roles: tuple[AgentRole, ...]
    policy: RuntimePolicy
    authority: Mapping[str, Any]

    def get(self, role_id: str) -> AgentRole:
        for role in self.roles:
            if role.role_id == role_id:
                return role
        raise KeyError(f"Unknown agent role: {role_id}")

    @property
    def nexus(self) -> AgentRole:
        return self.get(NEXUS_ROLE_ID)

    @property
    def departments(self) -> tuple[str, ...]:
        return tuple(sorted({role.department for role in self.roles}))

    def specialists(self) -> tuple[AgentRole, ...]:
        return tuple(role for role in self.roles if role.role_id != NEXUS_ROLE_ID)


def _require_object(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CatalogValidationError(f"{label} must be an object")
    return value


def _require_nonempty_strings(value: Any, label: str, *, minimum: int = 1) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) < minimum:
        raise CatalogValidationError(f"{label} must contain at least {minimum} strings")
    cleaned = tuple(str(item).strip() for item in value)
    if any(not item for item in cleaned):
        raise CatalogValidationError(f"{label} cannot contain blank values")
    return cleaned


def _parse_role(raw: Any, index: int) -> AgentRole:
    row = _require_object(raw, f"roles[{index}]")
    role_id = str(row.get("id") or "").strip()
    name = str(row.get("name") or "").strip()
    department = str(row.get("department") or "").strip()
    mission = str(row.get("mission") or "").strip()
    if not _ROLE_ID.fullmatch(role_id):
        raise CatalogValidationError(f"roles[{index}].id is invalid: {role_id!r}")
    if len(name) < 3 or len(department) < 3 or len(mission) < 24:
        raise CatalogValidationError(f"Role {role_id} needs a meaningful name, department, and mission")
    capabilities = _require_nonempty_strings(
        row.get("capabilities"), f"Role {role_id} capabilities", minimum=2
    )
    tools = _require_nonempty_strings(row.get("allowed_tools"), f"Role {role_id} allowed_tools")
    for tool in tools:
        lowered = tool.lower()
        has_order_tool = re.search(r"(^|_)orders?($|_)", lowered) is not None
        if has_order_tool or any(fragment in lowered for fragment in _FORBIDDEN_TOOL_FRAGMENTS):
            raise CatalogValidationError(f"Role {role_id} requests forbidden tool {tool!r}")
    return AgentRole(
        role_id=role_id,
        name=name,
        department=department,
        mission=mission,
        capabilities=capabilities,
        allowed_tools=tools,
        final_response_owner=row.get("final_response_owner") is True,
        continuous_improvement=row.get("continuous_improvement") is True,
        may_delegate=row.get("may_delegate") is True,
    )


def _parse_policy(raw: Any) -> RuntimePolicy:
    row = _require_object(raw, "runtime")
    retry = _require_object(row.get("retry"), "runtime.retry")
    rate = _require_object(row.get("rate_limit"), "runtime.rate_limit")
    max_concurrency = int(row.get("max_concurrency", HARD_MAX_CONCURRENCY))
    max_specialists = int(row.get("max_specialists_per_job", 8))
    max_attempts = int(retry.get("max_attempts", 3))
    backoff = tuple(int(value) for value in retry.get("backoff_seconds", [1, 5, 15]))
    calls_per_minute = int(rate.get("calls_per_minute", 30))
    burst = int(rate.get("burst", HARD_MAX_CONCURRENCY))
    if not 1 <= max_concurrency <= HARD_MAX_CONCURRENCY:
        raise CatalogValidationError(
            f"runtime.max_concurrency must be between 1 and {HARD_MAX_CONCURRENCY}"
        )
    if not 1 <= max_specialists <= 16:
        raise CatalogValidationError("runtime.max_specialists_per_job must be between 1 and 16")
    if not 1 <= max_attempts <= 5 or not backoff or any(value < 0 for value in backoff):
        raise CatalogValidationError("runtime.retry is outside the bounded retry policy")
    if calls_per_minute < 1 or not 1 <= burst <= HARD_MAX_CONCURRENCY:
        raise CatalogValidationError("runtime.rate_limit is invalid")
    return RuntimePolicy(
        max_concurrency=max_concurrency,
        max_specialists_per_job=max_specialists,
        retry=RetryPolicy(max_attempts=max_attempts, backoff_seconds=backoff),
        rate_limit=RateLimitPolicy(calls_per_minute=calls_per_minute, burst=burst),
    )


def load_agent_catalog(path: Path | str = DEFAULT_CATALOG_PATH) -> AgentCatalog:
    """Load and fail closed on any organization or authority drift."""
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CatalogValidationError(f"Missing agent catalog: {source}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogValidationError(f"Invalid agent catalog: {source}") from exc
    root = _require_object(raw, "catalog")
    roles_raw = root.get("roles")
    if not isinstance(roles_raw, list) or len(roles_raw) != EXPECTED_ROLE_COUNT:
        actual = len(roles_raw) if isinstance(roles_raw, list) else 0
        raise CatalogValidationError(
            f"Catalog must register exactly {EXPECTED_ROLE_COUNT} roles; found {actual}"
        )
    roles = tuple(_parse_role(row, index) for index, row in enumerate(roles_raw))
    role_ids = [role.role_id for role in roles]
    if len(set(role_ids)) != len(role_ids):
        raise CatalogValidationError("Agent role ids must be unique")
    owners = [role for role in roles if role.final_response_owner]
    if len(owners) != 1 or owners[0].role_id != NEXUS_ROLE_ID:
        raise CatalogValidationError("NEXUS must be the single final-response owner")
    nexus = next((role for role in roles if role.role_id == NEXUS_ROLE_ID), None)
    if nexus is None or not nexus.may_delegate:
        raise CatalogValidationError("NEXUS must exist and own bounded delegation")
    stewards = [role for role in roles if role.continuous_improvement]
    if len(stewards) != 1 or stewards[0].role_id != IMPROVEMENT_ROLE_ID:
        raise CatalogValidationError("Exactly one continuous-improvement steward is required")
    if len({role.department for role in roles}) < 10:
        raise CatalogValidationError("The organization must span at least ten departments")

    authority = _require_object(root.get("authority"), "authority")
    if authority.get("mode") != "research_only":
        raise CatalogValidationError("Authority mode is hard-coded to research_only")
    unsafe = sorted(key for key in _REQUIRED_FALSE_AUTHORITY if authority.get(key) is not False)
    if unsafe:
        raise CatalogValidationError(f"Unsafe or missing authority flags: {', '.join(unsafe)}")
    allowed_true = {
        "may_read_saved_research",
        "may_compute_research",
        "may_propose_actions",
        "may_request_human_approval",
    }
    unknown_true = [
        str(key)
        for key, value in authority.items()
        if value is True and str(key).startswith("may_") and str(key) not in allowed_true
    ]
    if unknown_true:
        raise CatalogValidationError(f"Unsafe authority expansion: {', '.join(unknown_true)}")
    return AgentCatalog(
        schema_version=str(root.get("schema_version") or ""),
        roles=roles,
        policy=_parse_policy(root.get("runtime")),
        authority=dict(authority),
    )


def catalog_by_department(catalog: AgentCatalog | None = None) -> dict[str, list[dict[str, Any]]]:
    """Return a stable, UI-safe grouping without exposing provider configuration."""
    selected = catalog or load_agent_catalog()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for role in selected.roles:
        grouped.setdefault(role.department, []).append(
            {
                "id": role.role_id,
                "name": role.name,
                "mission": role.mission,
                "capabilities": list(role.capabilities),
                "final_response_owner": role.final_response_owner,
                "continuous_improvement": role.continuous_improvement,
            }
        )
    return grouped

