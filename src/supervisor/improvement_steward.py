"""NEXUS: bounded, goal-aware continuous-improvement status and proposals."""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from configs.supervisor import REPO_ROOT, SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import maintenance_lease, read_state, write_state

CONFIG_PATH = REPO_ROOT / "configs" / "improvement_steward.json"
REPORT_PATH = SUPERVISOR_DATA_DIR / "improvement_steward.json"
MANIFEST_PATH = REPO_ROOT / "configs" / "vp_manifest.json"
CYCLE_STATE_PATH = SUPERVISOR_DATA_DIR / "continuous_improvement.json"
CYCLE_LOCK_PATH = SUPERVISOR_DATA_DIR / "continuous_improvement.lock"
KNOWLEDGE_STATE_PATH = SUPERVISOR_DATA_DIR / "knowledge_pack_validation_latest.json"
KNOWLEDGE_PROMPT_PATH = REPO_ROOT / "docs" / "notebooklm_thesisforge_master_prompt.md"
AGENT_RUNTIME_PATH = REPO_ROOT / "data" / "orchestration" / "improvement_steward_runtime.sqlite3"

_ATTENTION_STATUSES = {
    "error",
    "fail",
    "partial",
    "no_improvement",
    "skipped",
    "needs_review",
    "not_ready",
    "not_started",
    "evidence_error",
}
_CAPABILITY_ATTENTION = {"not_run", "overdue", "partial", "state_error", "error", "skipped"}
_HARD_AUTHORITY = {
    "may_read_local_project_state": True,
    "may_run_existing_bounded_maintenance": True,
    "may_propose_upgrades": True,
    "may_use_configured_ai_provider": True,
    "may_auto_change_code": False,
    "may_auto_change_strategy_rules": False,
    "may_override_evidence_gates": False,
    "may_install_or_adopt_providers": False,
    "may_incur_unapproved_paid_calls": False,
    "may_publish_or_deploy": False,
    "may_request_or_use_credentials": False,
    "may_place_orders": False,
    "may_control_broker_or_evaluation_accounts": False,
}

_ZERO_AUTHORITY_ACTIONS = {
    "code_changes": 0,
    "strategy_rule_changes": 0,
    "evidence_gate_changes": 0,
    "knowledge_activations": 0,
    "provider_or_model_adoptions": 0,
    "credential_actions": 0,
    "installs": 0,
    "deployments": 0,
    "publishes": 0,
    "broker_calls": 0,
    "evaluation_account_actions": 0,
    "order_actions": 0,
}


def _read_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Missing {label}: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid {label}: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _content_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        return None
    return stamp.astimezone(timezone.utc)


def _authority_snapshot(config: Mapping[str, Any]) -> tuple[dict[str, bool], list[str]]:
    """Enforce non-expandable code-level authority regardless of mutable config."""
    configured = config.get("authority")
    configured = configured if isinstance(configured, Mapping) else {}
    violations: list[str] = []
    authority: dict[str, bool] = {}
    for key, ceiling in _HARD_AUTHORITY.items():
        if key not in configured:
            violations.append(f"missing:{key}")
        if ceiling:
            # Configuration may further restrict a safe research permission.
            authority[key] = configured.get(key) is True
        else:
            authority[key] = False
            if configured.get(key) is not False:
                violations.append(f"unsafe_or_missing:{key}")
    for key in sorted(set(configured) - set(_HARD_AUTHORITY)):
        violations.append(f"unknown:{key}")
    return authority, violations


def _goal_checks(
    goals: list[str],
    config: Mapping[str, Any],
    recorded_jobs: set[str],
) -> list[dict[str, Any]]:
    specs = {}
    for row in config.get("goal_monitors") or []:
        if isinstance(row, Mapping) and isinstance(row.get("goal"), str):
            specs[row["goal"]] = [str(name) for name in row.get("cycle_jobs") or []]
    checks = []
    for goal in goals:
        expected = specs.get(goal, [])
        observed = [name for name in expected if name in recorded_jobs]
        missing = [name for name in expected if name not in recorded_jobs]
        status = "observed" if expected and not missing else "partial" if observed else "unobserved"
        checks.append(
            {
                "goal": goal,
                "status": status,
                "monitoring_jobs": expected,
                "observed_jobs": observed,
                "missing_jobs": missing,
                "achievement_claimed": False,
            }
        )
    return checks


def _connection_snapshot() -> dict[str, Any]:
    """Audit availability without returning environment-variable names or values."""
    from src.research.connect_research import audit_connections

    audit = audit_connections()
    items = [
        {
            "label": item.get("label", "Unknown connection"),
            "connected": bool(item.get("connected")),
            "required": bool(item.get("required")),
            "unlocks": list(item.get("unlocks") or []),
        }
        for item in audit.get("api_keys", [])
    ]
    built_ins = [
        {
            "label": "Yahoo Finance",
            "connected": bool((audit.get("yahoo_finance") or {}).get("connected")),
            "required": True,
            "unlocks": list((audit.get("yahoo_finance") or {}).get("unlocks") or []),
        },
        {
            "label": "Saved official-source research cache",
            "connected": bool((audit.get("tv_mirror1") or {}).get("connected")),
            "required": False,
            "unlocks": list((audit.get("tv_mirror1") or {}).get("unlocks") or []),
        },
    ]
    rows = built_ins + items
    required_missing = [row["label"] for row in rows if row["required"] and not row["connected"]]
    return {
        "status": "needs_review" if required_missing else "available",
        "connected_count": sum(1 for row in rows if row["connected"]),
        "total_count": len(rows),
        "required_missing": required_missing,
        "items": rows,
        "credential_presence_checked": True,
        "secret_values_returned": False,
        "secret_values_persisted": False,
    }


def _capability_snapshot(*, now: datetime) -> dict[str, Any]:
    from src.supervisor.capability_watch import WATCH_PATH

    try:
        state = read_state(WATCH_PATH)
    except (ValueError, OSError):
        return {
            "status": "state_error",
            "last_checked_at": None,
            "pending_change_count": 0,
            "providers": [],
            "failures": [],
            "auto_implement": False,
        }
    if not state:
        return {
            "status": "not_run",
            "last_checked_at": None,
            "next_check_at": None,
            "pending_change_count": 0,
            "providers": [],
            "failures": [],
            "auto_implement": False,
        }
    providers = [
        {
            "provider": provider,
            "status": row.get("status", "not_checked"),
            "checked_at": row.get("checked_at") or row.get("attempted_at"),
        }
        for provider, row in sorted((state.get("sources") or {}).items())
        if isinstance(row, dict)
    ]
    status = str(state.get("status") or "not_run")
    next_check = _parse_time(state.get("next_check_at"))
    if next_check and next_check < now:
        status = "overdue"
    return {
        "status": status,
        "last_checked_at": state.get("generated_at"),
        "next_check_at": state.get("next_check_at"),
        "pending_change_count": len(state.get("pending_changes") or []),
        "providers": providers,
        "failures": list(state.get("failures") or []),
        "auto_implement": False,
    }


def _knowledge_snapshot() -> dict[str, Any]:
    """Describe versioned knowledge candidates without trusting or activating them."""
    from src.research.knowledge_pack_import import verify_knowledge_candidate_receipt

    prompt_sha = _sha256(KNOWLEDGE_PROMPT_PATH) if KNOWLEDGE_PROMPT_PATH.is_file() else None
    try:
        validation = read_state(KNOWLEDGE_STATE_PATH)
    except (ValueError, OSError):
        validation = {"status": "state_error"}
    receipt_verified = verify_knowledge_candidate_receipt(validation) if validation else False
    valid = receipt_verified and (
        str(validation.get("status") or "").lower()
        in {"valid", "accepted_research_only", "validated_candidate"}
        and (validation.get("valid") is True or validation.get("accepted") is True)
    )
    pack_sha = validation.get("pack_sha256") if valid else None
    registry_sha = validation.get("trusted_registry_sha256") if valid else None
    version = (
        validation.get("candidate_version")
        or validation.get("pack_version")
        or validation.get("pack_id")
    ) if valid else None
    gaps: list[str] = []
    if not prompt_sha:
        gaps.append("Notebook knowledge-extraction prompt is missing.")
    if not validation:
        gaps.append("No validated versioned knowledge-pack candidate is registered.")
    elif not valid:
        gaps.append("Latest knowledge-pack candidate is absent, tampered, or failed strict validation.")
    if valid and (not pack_sha or not registry_sha or not version):
        gaps.append("Validated knowledge candidate lacks a version or content/trust digest.")
    return {
        "schema_version": "thesisforge_knowledge_state_1",
        "expected_pack_schema": "thesisforge_knowledge_pack_v3",
        "validation_status": "validated_candidate" if valid and not gaps else (
            "not_registered" if not validation else "needs_review"
        ),
        "candidate_version": version,
        "candidate_receipt_sha256": validation.get("candidate_receipt_sha256") if valid else None,
        "candidate_receipt_verified": receipt_verified,
        "pack_sha256": pack_sha,
        "registry_sha256": registry_sha,
        "prompt_sha256": prompt_sha,
        "activated": False,
        "ingestion_performed": False,
        "activation_requires_explicit_human_approval": True,
        "rollback_receipt_required": True,
        "gaps": gaps,
        "note": (
            "Remote or imported text remains inert. A validated candidate is not active "
            "knowledge and cannot change rules, prompts, or authority in this cycle."
        ),
    }


def _evidence_gaps(
    *,
    missing_jobs: list[str],
    attention_jobs: list[dict[str, Any]],
    goal_gaps: list[dict[str, Any]],
) -> list[dict[str, str]]:
    gaps: list[dict[str, str]] = []
    for name in missing_jobs:
        gaps.append({"kind": "missing_job", "subject": name, "status": "missing"})
    for row in attention_jobs:
        gaps.append(
            {
                "kind": "job_outcome",
                "subject": str(row.get("job") or "unknown"),
                "status": str(row.get("status") or "unknown"),
            }
        )
    for row in goal_gaps:
        gaps.append(
            {
                "kind": "goal_observation",
                "subject": str(row.get("goal") or "unknown"),
                "status": str(row.get("status") or "unobserved"),
            }
        )
    return gaps[:32]


def _queue(
    *,
    missing_jobs: list[str],
    attention_jobs: list[dict[str, Any]],
    connections: Mapping[str, Any],
    capability: Mapping[str, Any],
    goal_gaps: list[dict[str, Any]],
    authority_violations: list[str],
    knowledge: Mapping[str, Any],
) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []

    def add(priority: str, category: str, title: str, reason: str, acceptance: str, owner_action: str) -> None:
        proposals.append(
            {
                "priority": priority,
                "category": category,
                "title": title,
                "reason": reason,
                "acceptance_test": acceptance,
                "owner_action": owner_action,
                "auto_apply": False,
                "requires_human_approval": True,
                "approval_state": "pending",
                "material_mutation": True,
            }
        )

    if missing_jobs:
        add(
            "P0",
            "operations",
            "Restore required evidence jobs",
            "Required cycle jobs were not recorded: " + ", ".join(missing_jobs),
            "A bounded cycle records every required job with a terminal status and timestamps.",
            "Inspect the cycle failure and approve only a narrow repair after reproduction.",
        )
    if attention_jobs:
        summary = ", ".join(f"{row.get('job')}={row.get('status')}" for row in attention_jobs[:6])
        add(
            "P0",
            "evidence",
            "Resolve fail-visible maintenance results",
            summary,
            "The affected job passes its own deterministic checks without hiding null or adverse evidence.",
            "Review the recorded error/status and approve a testable repair; do not weaken gates.",
        )
    if connections.get("required_missing"):
        add(
            "P1",
            "connections",
            "Review required research connections",
            "Missing required connections: " + ", ".join(connections["required_missing"]),
            "The connection audit reports available without exposing or persisting secret values.",
            "Choose whether to configure the connection manually; NEXUS cannot request or install credentials.",
        )
    if goal_gaps:
        add(
            "P1",
            "governance",
            "Close goal-observation gaps",
            f"{len(goal_gaps)} project goal(s) lack all configured cycle observations.",
            "Each declared goal has explicit, dated monitoring evidence or an honestly documented unobservable boundary.",
            "Approve a bounded telemetry or audit addition; this does not claim the goal is achieved.",
        )
    if capability.get("status") in _CAPABILITY_ATTENTION:
        add(
            "P1",
            "ai_capability",
            "Restore the official capability watch",
            f"Capability watch status is {capability.get('status')}.",
            "The allowlisted release watcher records a dated terminal result without adopting any provider or model.",
            "Inspect the watcher receipt; do not install or adopt a capability automatically.",
        )
    if capability.get("pending_change_count"):
        add(
            "P1",
            "ai_capability",
            "Evaluate official AI capability changes",
            f"{capability['pending_change_count']} official release-page change(s) await evaluation.",
            "Offline and frozen research evals show no critical regression before any owner-reviewed adoption.",
            "Approve a bounded comparison; no automatic provider or model adoption.",
        )
    if authority_violations:
        add(
            "P0",
            "authority",
            "Repair steward authority configuration",
            "The mutable configuration disagrees with the code-enforced authority ceiling.",
            "Configuration exactly matches the non-expandable code-level authority contract.",
            "Review the config diff; NEXUS remains hard-denied from every sensitive action.",
        )
    if knowledge.get("gaps"):
        add(
            "P1",
            "knowledge",
            "Prepare a versioned trusted knowledge candidate",
            "; ".join(str(item) for item in knowledge.get("gaps") or []),
            "A strict v3 candidate records a version plus pack and trusted-registry digests; it remains inactive.",
            "Validate the candidate, inspect its sources, and explicitly approve a separate activation with rollback metadata.",
        )
    if not proposals:
        add(
            "P2",
            "governance",
            "Hold the line and collect forward evidence",
            "No new operational defect is visible in the saved steward inputs.",
            "The next scheduled cycle remains complete and prospective evidence advances only with real eligible sessions.",
            "No change required; review the next dated report.",
        )
    return proposals


def build_improvement_steward_report(
    cycle_state: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
    persist: bool = False,
) -> dict[str, Any]:
    """Build a deterministic steward report from saved local state only."""
    now = now or datetime.now(timezone.utc)
    config = _read_object(CONFIG_PATH, "improvement-steward config")
    manifest = _read_object(MANIFEST_PATH, "VP goal manifest")
    jobs = [dict(row) for row in (cycle_state or {}).get("jobs", []) if isinstance(row, Mapping)]
    recorded = {str(row.get("job")) for row in jobs}
    required = list(config.get("required_cycle_jobs") or [])
    missing = [name for name in required if name not in recorded]
    attention = [
        row for row in jobs
        if row.get("job") != "improvement_steward"
        and str(row.get("status", "")).strip().lower() in _ATTENTION_STATUSES
    ]
    connections = _connection_snapshot()
    capability = _capability_snapshot(now=now)
    authority, authority_violations = _authority_snapshot(config)
    goals = [str(goal) for goal in manifest.get("goals") or []]
    goal_checks = _goal_checks(goals, config, recorded)
    goal_gaps = [row for row in goal_checks if row["status"] != "observed"]
    knowledge = _knowledge_snapshot()
    evidence_gaps = _evidence_gaps(
        missing_jobs=missing,
        attention_jobs=attention,
        goal_gaps=goal_gaps,
    )
    cycle_status = str((cycle_state or {}).get("status") or "not_run")
    status = (
        "not_run" if not cycle_state
        else "needs_review" if missing or attention or connections["required_missing"] or goal_gaps
        or authority_violations or capability["status"] in _CAPABILITY_ATTENTION
        or capability.get("pending_change_count") or knowledge.get("gaps")
        else "running" if cycle_status == "running"
        else "monitoring"
    )
    report = {
        "schema_version": "thesisforge_improvement_steward_report_1",
        "generated_at": now.isoformat(),
        "status": status,
        "bot": dict(config.get("identity") or {}),
        "mission": config.get("mission"),
        "cadence": dict(config.get("cadence") or {}),
        "goal_alignment": {
            "source": config.get("goal_source"),
            "source_sha256": _sha256(MANIFEST_PATH),
            "goal_count": len(goals),
            "goals": goals,
            "checks": goal_checks,
            "observed_goal_count": len(goal_checks) - len(goal_gaps),
            "uncovered_goal_count": len(goal_gaps),
            "note": "Observed means configured monitoring jobs were recorded; it never means the goal has been achieved.",
        },
        "configuration_sha256": _sha256(CONFIG_PATH),
        "cycle": {
            "status": (cycle_state or {}).get("status", "not_run"),
            "started_at": (cycle_state or {}).get("started_at"),
            "last_completed_at": (cycle_state or {}).get("last_completed_at"),
            "required_jobs": required,
            "recorded_jobs": sorted(recorded),
            "missing_required_jobs": missing,
            "attention_jobs": attention,
        },
        "connections": connections,
        "capability_watch": capability,
        "knowledge_state": knowledge,
        "evidence_gaps": evidence_gaps,
        "improvement_queue": _queue(
            missing_jobs=missing,
            attention_jobs=attention,
            connections=connections,
            capability=capability,
            goal_gaps=goal_gaps,
            authority_violations=authority_violations,
            knowledge=knowledge,
        ),
        "authority": authority,
        "authority_config_violations": authority_violations,
        "engine_agent": {
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "requested_provider": "not_invoked",
            "effective_provider": "local_deterministic",
            "requested_model": None,
            "effective_model": None,
            "mode": "rules_only",
            "provider_attempted": False,
            "ai_call_occurred": False,
            "provider_calls": 0,
            "max_provider_calls": int(config.get("limits", {}).get("max_provider_calls_per_cycle", 1)),
            "fallback_reason": None,
            "usage": {},
            "started_at": None,
            "completed_at": None,
            "status": "not_invoked",
            "authority_actions": dict(_ZERO_AUTHORITY_ACTIONS),
        },
        "execution_receipt": {
            "provider_calls": 0,
            "paid_model_calls": None,
            "provider_billing_status": "provider_authoritative_unknown",
            **_ZERO_AUTHORITY_ACTIONS,
            "automatic_code_changes": 0,
            "automatic_gate_or_rule_changes": 0,
            "automatic_installs": 0,
            "automatic_deployments": 0,
        },
        "limitations": [
            "This report reads saved local state; it does not prove a daemon is currently running.",
            "Capability watching detects allowlisted documentation changes, not model quality or availability.",
            "Connection availability does not establish data correctness, freshness, or research reliability.",
            "NEXUS proposes upgrades for human review and does not self-modify the project.",
        ],
    }
    if persist:
        write_state(REPORT_PATH, report)
    return report


class _StewardOnlyProvider:
    """Use rules for routing/synthesis and at most one configured AI review."""

    provider_id = "bounded_steward_review"

    def __init__(self, configured: Any, fallback: Any):
        self.configured = configured
        self.fallback = fallback
        self.provider_attempted = False
        self.fallback_reason: str | None = None
        self.effective_provider = fallback.provider_id
        self.effective_model: str | None = None
        self.usage: dict[str, Any] = {}

    async def plan(self, *, nexus: Any, goal: str, context: Mapping[str, Any], catalog: Any) -> Any:
        from src.orchestration.models import ProviderResult

        return ProviderResult(
            provider=self.fallback.provider_id,
            ai_call_occurred=False,
            content={
                "selected_role_ids": ["continuous_improvement_steward"],
                "routing_basis": "hard-bounded engine stewardship cycle",
                "suggested_actions": [],
                "limitations": ["Exactly one improvement-steward review is permitted."],
            },
        )

    async def run_specialist(
        self,
        *,
        role: Any,
        goal: str,
        context: Mapping[str, Any],
        plan: Mapping[str, Any],
    ) -> Any:
        self.provider_attempted = True
        try:
            result = await self.configured.run_specialist(
                role=role,
                goal=goal,
                context=context,
                plan=plan,
            )
        except Exception as exc:
            # The exception text may contain request details. Persist only its type.
            self.fallback_reason = type(exc).__name__
            return await self.fallback.run_specialist(
                role=role,
                goal=goal,
                context=context,
                plan=plan,
            )
        self.effective_provider = result.provider
        self.effective_model = result.model
        self.usage = dict(result.usage or {})
        return result

    async def synthesize(
        self,
        *,
        nexus: Any,
        goal: str,
        context: Mapping[str, Any],
        plan: Mapping[str, Any],
        reports: Any,
    ) -> Any:
        return await self.fallback.synthesize(
            nexus=nexus,
            goal=goal,
            context=context,
            plan=plan,
            reports=reports,
        )


def _agent_context(report: Mapping[str, Any]) -> dict[str, Any]:
    """Bound model input to inspectable state; imported text never enters instructions."""
    return {
        "ticker": "SYSTEM",
        "cycle_status": (report.get("cycle") or {}).get("status"),
        "goal_checks": (report.get("goal_alignment") or {}).get("checks", [])[:12],
        "evidence_gaps": list(report.get("evidence_gaps") or [])[:32],
        "knowledge_state": dict(report.get("knowledge_state") or {}),
        "capability_watch": {
            key: (report.get("capability_watch") or {}).get(key)
            for key in ("status", "last_checked_at", "pending_change_count", "failures")
        },
        "job_outcomes": list((report.get("cycle") or {}).get("attention_jobs") or [])[:16],
        "existing_proposals": [
            {
                "priority": row.get("priority"),
                "category": row.get("category"),
                "title": row.get("title"),
                "reason": row.get("reason"),
            }
            for row in (report.get("improvement_queue") or [])[:12]
            if isinstance(row, Mapping)
        ],
        "hard_boundary": {
            "output_is_inert_display_text": True,
            "human_approval_required_for_material_mutations": True,
            "may_edit_code_or_rules": False,
            "may_change_gates": False,
            "may_activate_knowledge": False,
            "may_install_or_adopt_provider": False,
            "may_deploy_or_publish": False,
            "may_use_credentials": False,
            "may_control_accounts_or_orders": False,
        },
        "input_sha256": _content_sha256(
            {
                "cycle": report.get("cycle"),
                "goals": report.get("goal_alignment"),
                "knowledge": report.get("knowledge_state"),
                "capability": report.get("capability_watch"),
            }
        ),
    }


def _safe_agent_actions(values: Any) -> tuple[list[str], list[dict[str, str]]]:
    """Quarantine model text that asks for an action outside proposal authority."""
    forbidden = (
        "place order",
        "execute trade",
        "live trade",
        "evaluation account",
        "api key",
        "credential",
        "password",
        "override gate",
        "weaken gate",
        "disable gate",
        "auto-apply",
        "automatically apply",
        "edit code",
        "modify code",
        "change code",
        "rewrite code",
        "production rule",
        "change rule",
        "modify rule",
        "promote model",
        "production promotion",
        "change production",
        "funded account",
        "broker",
        "buy shares",
        "sell shares",
        "trading signal",
        "secret",
        "token value",
        "deploy",
        "publish",
        "install provider",
        "activate knowledge",
    )
    accepted: list[str] = []
    quarantined: list[dict[str, str]] = []
    for raw in values if isinstance(values, list) else []:
        text = " ".join(str(raw).split())[:400]
        if not text:
            continue
        if any(marker in text.lower() for marker in forbidden):
            quarantined.append(
                {
                    "text": text,
                    "reason": "outside_steward_proposal_authority",
                    "execution_effect": "none",
                }
            )
        elif text not in accepted:
            accepted.append(text)
    return accepted[:4], quarantined[:8]


async def _run_engine_agent_job(report: Mapping[str, Any], configured: Any) -> tuple[dict[str, Any], _StewardOnlyProvider]:
    from src.orchestration.catalog import load_agent_catalog
    from src.orchestration.runtime import LocalDeterministicProvider, StandaloneOrchestrator
    from src.orchestration.task_store import TaskStore

    fallback = LocalDeterministicProvider()
    provider = _StewardOnlyProvider(configured, fallback)
    runtime = StandaloneOrchestrator(
        TaskStore(AGENT_RUNTIME_PATH),
        catalog=load_agent_catalog(),
        provider=provider,
        max_concurrency=1,
    )
    queued = runtime.submit_goal(
        (
            "Improve and audit ThesisForge using only the supplied system-health, evidence, "
            "capability, and versioned-knowledge state. Return inert, bounded proposals for "
            "human review; do not prescribe or perform any mutation."
        ),
        context=_agent_context(report),
        requested_by="thesisforge_engine_scheduler",
    )
    completed = await runtime.run_job(queued["job_id"])
    return completed, provider


def run_engine_agent_review(
    report: dict[str, Any],
    *,
    now: datetime | None = None,
    allow_provider: bool = True,
) -> dict[str, Any]:
    """Run one bounded in-engine steward review, falling back transparently."""
    from src.ai.llm_cost_control import cost_report
    from src.orchestration.runtime import (
        GoogleGeminiProvider,
        LocalDeterministicProvider,
        _configured_provider_name,
        _provider_from_environment,
    )

    started = now or datetime.now(timezone.utc)
    config = _read_object(CONFIG_PATH, "improvement-steward config")
    max_calls = max(0, min(int((config.get("limits") or {}).get("max_provider_calls_per_cycle", 1)), 1))
    requested_provider = _configured_provider_name()
    before = cost_report()
    requested_model: str | None = None
    completed: dict[str, Any] = {}
    wrapper: _StewardOnlyProvider | None = None
    fallback_reason: str | None = None

    if not allow_provider or max_calls == 0 or requested_provider in {"", "local", "deterministic"}:
        fallback_reason = (
            "provider_disabled_for_cycle"
            if not allow_provider or max_calls == 0
            else "local_provider_configured"
        )
    else:
        try:
            configured = _provider_from_environment()
            requested_model = getattr(configured, "model", None)
            # The default Gemini adapter may try a second model after a transient
            # failure. The maintenance cycle chooses its lightweight fallback
            # explicitly so this cycle can make at most one network request.
            if isinstance(configured, GoogleGeminiProvider) and configured.model == configured.default_model:
                configured = GoogleGeminiProvider(model=configured.fallback_model, max_turns=1)
            elif hasattr(configured, "max_turns"):
                configured.max_turns = 1
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                completed, wrapper = asyncio.run(_run_engine_agent_job(report, configured))
            else:
                fallback_reason = "active_event_loop_requires_rules_fallback"
        except Exception as exc:
            fallback_reason = type(exc).__name__

    after = cost_report()
    call_delta = max(0, int(after.get("calls_today") or 0) - int(before.get("calls_today") or 0))
    reports = ((completed.get("result") or {}).get("specialist_reports") or []) if completed else []
    specialist = reports[0] if reports and isinstance(reports[0], Mapping) else {}
    suggestions, quarantined = _safe_agent_actions(specialist.get("suggested_actions"))
    if wrapper and wrapper.fallback_reason:
        fallback_reason = wrapper.fallback_reason
    ai_called = bool(wrapper and wrapper.effective_provider != "local_deterministic" and completed)
    effective_provider = wrapper.effective_provider if wrapper else LocalDeterministicProvider.provider_id
    effective_model = wrapper.effective_model if wrapper else None
    mode = "configured_ai" if ai_called else "rules_fallback"
    bounded_provider_calls = (
        min(max_calls, max(1, int(wrapper.usage.get("requests", 0) or 0)))
        if ai_called and wrapper
        else 0
    )
    provider_call_count_status = (
        "verified_by_completed_bounded_provider_result"
        if ai_called
        else "unknown_after_failed_attempt"
        if wrapper and wrapper.provider_attempted
        else "not_attempted"
    )
    agent = {
        "process_owner": "thesisforge_engine_agent",
        "codex_automation_used": False,
        "requested_provider": requested_provider,
        "effective_provider": effective_provider,
        "requested_model": requested_model,
        "effective_model": effective_model,
        "mode": mode,
        "provider_attempted": bool(wrapper and wrapper.provider_attempted),
        "ai_call_occurred": ai_called,
        "provider_calls": bounded_provider_calls,
        "provider_call_count_status": provider_call_count_status,
        "account_budget_call_delta": call_delta,
        "unattributed_budget_call_delta": max(0, call_delta - bounded_provider_calls),
        "max_provider_calls": max_calls,
        "fallback_reason": fallback_reason,
        "usage": dict(wrapper.usage if wrapper else {}),
        "budget_before": {
            "calls_today": before.get("calls_today"),
            "estimated_usd": before.get("estimated_usd"),
            "max_calls_per_day": before.get("max_calls_per_day"),
        },
        "budget_after": {
            "calls_today": after.get("calls_today"),
            "estimated_usd": after.get("estimated_usd"),
            "max_calls_per_day": after.get("max_calls_per_day"),
        },
        "input_sha256": _agent_context(report)["input_sha256"],
        "started_at": started.isoformat(),
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "status": "completed_ai" if ai_called else "completed_rules_fallback",
        "output_is_inert": True,
        "human_approval_required": True,
        "authority_actions": dict(_ZERO_AUTHORITY_ACTIONS),
    }
    report["engine_agent"] = agent
    report["agent_output_quarantine"] = quarantined
    if quarantined:
        report["status"] = "needs_review"
        report["improvement_queue"].insert(
            0,
            {
                "priority": "P0",
                "category": "agent_output_boundary",
                "title": "Review quarantined engine-agent output",
                "reason": f"{len(quarantined)} suggestion(s) crossed the steward authority boundary.",
                "acceptance_test": "Unsafe output remains inert and the underlying prompt/eval issue is reproduced and resolved.",
                "owner_action": "Inspect the inert text; approve only a separately scoped, deterministic repair.",
                "auto_apply": False,
                "requires_human_approval": True,
                "approval_state": "pending",
                "material_mutation": True,
                "execution_effect": "none",
            },
        )
    for index, action in enumerate(suggestions, start=1):
        report["improvement_queue"].append(
            {
                "priority": "P2",
                "category": "engine_agent_proposal",
                "title": f"Agent review proposal {index}",
                "reason": action,
                "acceptance_test": "Owner defines a deterministic test before any implementation.",
                "owner_action": "Review, reject, or explicitly approve a separately scoped change.",
                "auto_apply": False,
                "requires_human_approval": True,
                "approval_state": "pending",
                "material_mutation": True,
                "execution_effect": "none",
                "source": "configured_agent_output_inert",
            }
        )
    report["execution_receipt"]["provider_calls"] = agent["provider_calls"]
    report["execution_receipt"]["account_budget_call_delta"] = call_delta
    report["execution_receipt"]["unattributed_global_budget_call_delta"] = max(
        0, call_delta - agent["provider_calls"]
    )
    report["execution_receipt"]["configured_ai_successes"] = 1 if ai_called else 0
    report["execution_receipt"]["provider_attempts"] = 1 if agent["provider_attempted"] else 0
    return report


def _cycle_runtime_health(*, now: datetime) -> dict[str, Any]:
    try:
        state = read_state(CYCLE_STATE_PATH)
    except (ValueError, OSError):
        return {"health": "state_error", "heartbeat_at": None, "heartbeat_age_hours": None}
    if not state:
        return {"health": "not_run", "heartbeat_at": None, "heartbeat_age_hours": None}
    heartbeat = _parse_time(state.get("heartbeat_at"))
    if not heartbeat or heartbeat > now:
        return {"health": "state_error", "heartbeat_at": state.get("heartbeat_at"), "heartbeat_age_hours": None}
    age = (now - heartbeat).total_seconds() / 3600
    with maintenance_lease(CYCLE_LOCK_PATH) as available:
        process_running = not available
    health = (
        "running" if process_running
        else "interrupted" if state.get("status") == "running"
        else "overdue" if age > 6
        else str(state.get("status") or "unknown")
    )
    return {
        "health": health,
        "heartbeat_at": heartbeat.isoformat(),
        "heartbeat_age_hours": round(age, 2),
        "process_running": process_running,
        "expected_interval_hours": 4,
    }


def improvement_steward_status(*, now: datetime | None = None) -> dict[str, Any]:
    """Return the saved report; bootstrap read-only identity when it has not run."""
    now = now or datetime.now(timezone.utc)
    try:
        report = read_state(REPORT_PATH)
    except (ValueError, OSError):
        return {
            "schema_version": "thesisforge_improvement_steward_report_1",
            "generated_at": None,
            "status": "state_error",
            "bot": {"name": "NEXUS", "title": "Continuous Improvement Steward", "workplace": "Upgrade Foundry"},
            "improvement_queue": [],
            "authority": dict(_HARD_AUTHORITY),
            "authority_config_violations": ["saved_report_invalid"],
            "execution_receipt": {"broker_calls": 0, "order_actions": 0, "automatic_code_changes": 0},
            "runtime": _cycle_runtime_health(now=now),
            "limitations": ["The saved NEXUS report is invalid and requires human review."],
        }
    had_saved_report = bool(report)
    if not report:
        report = build_improvement_steward_report(now=now, persist=False)
    runtime = _cycle_runtime_health(now=now)
    enriched = {**report, "runtime": runtime}
    try:
        cycle_state = read_state(CYCLE_STATE_PATH)
        from src.supervisor.continuous_improvement import verify_cycle_receipt

        enriched["cycle_receipt"] = cycle_state.get("cycle_receipt")
        enriched["cycle_receipt_verified"] = verify_cycle_receipt(cycle_state)
    except (ValueError, OSError):
        enriched["cycle_receipt"] = None
        enriched["cycle_receipt_verified"] = False
    generated = _parse_time(report.get("generated_at"))
    report_age = (now - generated).total_seconds() / 3600 if generated and generated <= now else None
    enriched["report_age_hours"] = round(report_age, 2) if report_age is not None else None
    if runtime["health"] == "running":
        enriched["status"] = "running"
    elif runtime["health"] in {"interrupted", "overdue", "state_error"} or (
        had_saved_report and runtime["health"] == "not_run"
    ) or (
        report and report_age is None
    ) or (report_age is not None and report_age > 6):
        enriched["status"] = "needs_review"
    return enriched
