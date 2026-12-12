"""Shared, research-only models for the standalone agent orchestrator."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


RESEARCH_ONLY_AUTHORITY: dict[str, bool | str] = {
    "mode": "research_only",
    "may_read_saved_research": True,
    "may_compute_research": True,
    "may_propose_actions": True,
    "may_request_human_approval": True,
    "may_change_strategy_rules": False,
    "may_override_evidence_gates": False,
    "may_publish_or_deploy": False,
    "may_request_or_store_credentials": False,
    "may_place_or_route_orders": False,
    "may_control_broker_or_evaluation_accounts": False,
}


class OrchestrationError(RuntimeError):
    """Base exception for standalone orchestration failures."""


class CatalogValidationError(OrchestrationError, ValueError):
    """Raised when the role catalog violates a hard invariant."""


class ProviderUnavailableError(OrchestrationError):
    """Raised when an explicitly selected AI provider cannot be used."""


class RateLimitExceeded(OrchestrationError):
    """Raised when a provider call would exceed the configured local budget."""


@dataclass(frozen=True)
class AgentRole:
    """One registered capability; roles are activated per job, not kept alive."""

    role_id: str
    name: str
    department: str
    mission: str
    capabilities: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    final_response_owner: bool = False
    continuous_improvement: bool = False
    may_delegate: bool = False


@dataclass(frozen=True)
class ProviderResult:
    """Provider output with explicit provenance about whether AI was called."""

    content: Mapping[str, Any]
    provider: str
    ai_call_occurred: bool
    model: str | None = None
    usage: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    backoff_seconds: tuple[int, ...] = (1, 5, 15)


@dataclass(frozen=True)
class RateLimitPolicy:
    calls_per_minute: int = 30
    burst: int = 4


@dataclass(frozen=True)
class RuntimePolicy:
    max_concurrency: int = 4
    max_specialists_per_job: int = 8
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    rate_limit: RateLimitPolicy = field(default_factory=RateLimitPolicy)

