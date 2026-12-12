"""Minimal standalone ThesisForge app routes.

The router is intentionally isolated from the legacy research dashboard.  It
only reads saved research unless a human explicitly submits a NEXUS question.
The question route delegates to ``src.orchestration.runtime`` when that module
is installed; it never pretends that a deterministic fallback is live AI.
"""

from __future__ import annotations

import importlib
import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, Mapping
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from src.app.trading_workspace import market_today, symbol
from src.app.deployment_config import auth_enabled


ROOT = Path(__file__).resolve().parents[2]
UI_PATH = ROOT / "src" / "ui" / "standalone_app.html"
STATIC_ROOT = ROOT / "static"

router = APIRouter()


class NexusQuestion(BaseModel):
    ticker: str = Field(default="QQQ", min_length=1, max_length=10)
    question: str = Field(min_length=1, max_length=2_000)


def _clean_ticker(value: str) -> str:
    try:
        return symbol(value)
    except (AttributeError, ValueError) as exc:
        raise HTTPException(422, "Use a stock or ETF symbol of up to 10 characters") from exc


def _same_origin(request: Request) -> None:
    """Require an explicit same-origin app request for provider-triggering calls."""
    if request.headers.get("X-ThesisForge-Request") != "1":
        raise HTTPException(403, "Submit questions from the ThesisForge app")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-origin requests are not allowed")
    client_host = str(request.client.host if request.client else "")
    if client_host not in {"127.0.0.1", "::1", "testclient"} and not auth_enabled():
        raise HTTPException(403, "Remote NEXUS requests require application authentication")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Cross-origin requests are not allowed")


def _resolve_runtime() -> ModuleType | None:
    """Return the optional orchestration runtime without installing anything."""
    try:
        return importlib.import_module("src.orchestration.runtime")
    except Exception:
        return None


def _provider_status() -> dict[str, Any]:
    runtime = _resolve_runtime()
    status_reader = getattr(runtime, "orchestration_provider_status", None) if runtime else None
    if callable(status_reader):
        try:
            raw = status_reader()
            return {
                "status": str(raw.get("status") or "UNKNOWN"),
                "available": raw.get("available") is True,
                "provider": str(raw.get("provider") or "unavailable"),
                "model_aliases": [],
                "model": raw.get("model"),
                "diagnostic": raw.get("diagnostic"),
                "last_success_at": raw.get("last_success_at"),
                "last_failure_at": raw.get("last_failure_at"),
                "call_performed": raw.get("call_performed") is True,
                "budget_configured": bool(
                    __import__("os").environ.get("THESIQ_LLM_DAILY_BUDGET_USD", "").strip()
                ),
            }
        except Exception:
            pass
    try:
        from src.ai.provider_registry import get_provider_status

        raw = get_provider_status()
        return {
            "status": str(raw.get("status") or "UNKNOWN"),
            "available": raw.get("llm_enabled") is True,
            "provider": str(raw.get("provider") or "unavailable"),
            "model_aliases": list(raw.get("model_aliases") or []),
            "model": raw.get("model"),
            "diagnostic": raw.get("reason"),
            "last_success_at": None,
            "last_failure_at": None,
            "call_performed": False,
            "budget_configured": bool(str(raw.get("daily_budget_usd") or "").strip()),
        }
    except Exception:
        return {
            "status": "UNAVAILABLE",
            "available": False,
            "provider": "unavailable",
            "model_aliases": [],
            "model": None,
            "diagnostic": None,
            "last_success_at": None,
            "last_failure_at": None,
            "call_performed": False,
            "budget_configured": False,
        }


def _provider_family(provider: Any, detail: str = "") -> str:
    """Normalize provider aliases without exposing credentials or raw SDK state."""
    label = f"{provider or ''} {detail}".lower()
    if any(marker in label for marker in ("google_genai", "google_gemini", "gemini")):
        return "gemini"
    if "openai" in label:
        return "openai"
    return "unknown"


def _provider_error_response(exc: Exception) -> tuple[dict[str, Any], int]:
    """Translate provider failures into truthful, provider-aware UI guidance."""
    provider_state = _provider_status()
    provider = str(provider_state.get("provider") or "unavailable")
    detail = " ".join(
        part
        for part in (
            str(exc),
            str(provider_state.get("status") or ""),
            str(provider_state.get("diagnostic") or ""),
        )
        if part
    ).lower()
    family = _provider_family(provider, detail)

    openai_credits = any(
        marker in detail
        for marker in (
            "credits_required",
            "credit_balance_exhausted",
            "insufficient_quota",
            "no credits remaining",
            "credits are exhausted",
        )
    )
    gemini_quota = family == "gemini" and any(
        marker in detail
        for marker in (
            "credits_required",
            "credit_balance_exhausted",
            "insufficient_quota",
            "credits are exhausted",
            "resource_exhausted",
            "quota exceeded",
            "quota_exceeded",
            "quota exhausted",
            "quota_exhausted",
            "billing details",
        )
    )
    authentication_failed = any(
        marker in detail
        for marker in (
            "authentication_failed",
            "invalid_api_key",
            "api key not valid",
            "api key is missing",
            "missing api key",
            "api_key or google_api_key is missing",
            "missing or a placeholder",
            "unauthenticated",
            "permission_denied",
        )
    )
    local_budget_limited = type(exc).__name__ == "RateLimitExceeded" and any(
        marker in detail
        for marker in (
            "local daily budget",
            "daily_call_limit_reached",
            "daily_budget_would_be_exceeded",
        )
    )
    rate_limited = any(
        marker in detail
        for marker in (
            "rate_limited",
            "rate limit",
            "ratelimit",
            "local provider budget reached",
            "429",
        )
    )

    if local_budget_limited:
        return (
            {
                "status": "AI_LOCAL_BUDGET_REACHED",
                "message": (
                    "ThesisForge reached its local daily AI-call ceiling. "
                    "Increase THESIQ_LLM_MAX_CALLS_PER_DAY deliberately or wait for the UTC reset."
                ),
                "diagnostic": "LOCAL_AI_BUDGET_REACHED",
                "help_url": None,
                "provider": provider,
            },
            429,
        )
    if gemini_quota:
        return (
            {
                "status": "AI_QUOTA_EXHAUSTED",
                "message": (
                    "Google Gemini is configured, but its current API quota is exhausted. "
                    "Check the Gemini quota or billing tier, then retry."
                ),
                "diagnostic": "GEMINI_QUOTA_EXHAUSTED",
                "help_url": "https://ai.google.dev/gemini-api/docs/rate-limits",
                "provider": provider,
            },
            429,
        )
    if openai_credits:
        return (
            {
                "status": "AI_CREDITS_REQUIRED",
                "message": (
                    "OpenAI is configured, but this API organization has no credits remaining. "
                    "Add API credits, then retry; FORGE will use OpenAI automatically."
                ),
                "diagnostic": "OPENAI_CREDITS_REQUIRED",
                "help_url": "https://platform.openai.com/settings/organization/billing/",
                "provider": provider,
            },
            402,
        )
    if authentication_failed:
        if family == "gemini":
            message = (
                "Google Gemini rejected or could not find the configured API key. "
                "Create or verify the key in Google AI Studio, then retry."
            )
            diagnostic = "GEMINI_AUTHENTICATION_FAILED"
            help_url = "https://aistudio.google.com/app/apikey"
        elif family == "openai":
            message = "OpenAI rejected the configured API key. Verify the key, then retry."
            diagnostic = "OPENAI_AUTHENTICATION_FAILED"
            help_url = "https://platform.openai.com/api-keys"
        else:
            message = "The configured AI provider rejected its API credentials. Verify them, then retry."
            diagnostic = "AI_AUTHENTICATION_FAILED"
            help_url = None
        return (
            {
                "status": "AI_AUTHENTICATION_FAILED",
                "message": message,
                "diagnostic": diagnostic,
                "help_url": help_url,
                "provider": provider,
            },
            503,
        )
    if rate_limited:
        provider_name = "Google Gemini" if family == "gemini" else "OpenAI" if family == "openai" else "The AI provider"
        return (
            {
                "status": "AI_RATE_LIMITED",
                "message": f"{provider_name} temporarily rate-limited FORGE. Wait briefly, then retry.",
                "diagnostic": "AI_RATE_LIMITED",
                "help_url": (
                    "https://ai.google.dev/gemini-api/docs/rate-limits"
                    if family == "gemini"
                    else None
                ),
                "provider": provider,
            },
            429,
        )
    provider_name = "Google Gemini" if family == "gemini" else "OpenAI" if family == "openai" else "its configured AI provider"
    return (
        {
            "status": "AI_UNAVAILABLE",
            "message": f"FORGE could not reach {provider_name}. Check the provider configuration and retry.",
            "diagnostic": type(exc).__name__,
            "help_url": None,
            "provider": provider,
        },
        503,
    )


def _runtime_capability(runtime: ModuleType | None = None) -> dict[str, Any]:
    runtime = runtime if runtime is not None else _resolve_runtime()
    if runtime is None:
        return {
            "available": False,
            "status": "NOT_INSTALLED",
            "chat_available": False,
            "message": "The NEXUS orchestration runtime is not installed. No AI response will be simulated.",
        }
    ask = getattr(runtime, "ask_nexus", None)
    return {
        "available": True,
        "status": "CONNECTED" if callable(ask) else "INCOMPLETE",
        "chat_available": callable(ask),
        "message": (
            "FORGE runtime is connected. Provider availability is reported separately; questions run only when you submit them."
            if callable(ask)
            else "The runtime loaded but does not expose ask_nexus."
        ),
    }


def _verified_status(ticker: str) -> dict[str, Any]:
    """Build one compact, read-only view from existing path-bound evidence."""
    try:
        from src.assistant.forge_vp import build_vp_context

        context = build_vp_context(ticker, root=ROOT, as_of=market_today())
        reliability = context.get("reliability") or {}
        prospective = context.get("prospective") or {}
        prospective_inventory = prospective.get("inventory") or {}
        status = str(context.get("effective_status") or "NOT_EVALUATED")
        passed = int(reliability.get("passed_gate_count") or 0)
        total = int(reliability.get("total_gate_count") or 0)
        next_actions = [str(item) for item in reliability.get("next_actions") or [] if item]
        sources = []
        for row in context.get("sources") or []:
            if not isinstance(row, Mapping) or not row.get("path"):
                continue
            sources.append(
                {
                    "path": str(row.get("path")),
                    "sha256": str(row.get("sha256") or ""),
                    "verification": str(row.get("verification") or "not independently verified"),
                }
            )
        return {
            "status": status,
            "passed_gates": passed,
            "total_gates": total,
            "receipt_verified": reliability.get("receipt_verified") is True,
            "next_actions": next_actions[:6],
            "sources": sources[:20],
            "limitations": [str(item) for item in reliability.get("reasons") or [] if item][:8],
            "context_sha256": str(context.get("context_sha256") or ""),
            "order_flow_status": str(
                ((context.get("order_flow") or {}).get("capability_audit") or {}).get("status")
                or "NOT_EVALUATED"
            ),
            "prospective_status": str(prospective.get("status") or "NOT_EVALUATED"),
            "prospective_status_scope": str(
                prospective.get("status_scope")
                or "receipt_bound_exact_canonical_strategy"
            ),
            "prospective_strategy_version": str(
                prospective.get("strategy_version") or ""
            ),
            "prospective_source_manifest_sha256": str(
                prospective.get("source_manifest_sha256") or ""
            ),
            "prospective_inventory_status": str(
                prospective_inventory.get("status") or "NOT_EVALUATED"
            ),
        }
    except Exception:
        return {
            "status": "NOT_EVALUATED",
            "passed_gates": 0,
            "total_gates": 0,
            "receipt_verified": False,
            "next_actions": ["Repair or create the canonical saved evidence packet before drawing a conclusion."],
            "sources": [],
            "limitations": ["Canonical saved evidence could not be verified."],
            "context_sha256": "",
            "order_flow_status": "NOT_EVALUATED",
            "prospective_status": "NOT_EVALUATED",
            "prospective_status_scope": "receipt_bound_exact_canonical_strategy",
            "prospective_strategy_version": "",
            "prospective_source_manifest_sha256": "",
            "prospective_inventory_status": "NOT_EVALUATED",
        }


def _paper_status(ticker: str) -> dict[str, Any]:
    try:
        from src.research.paper_status import build_paper_status

        raw = build_paper_status(ticker, paper_root=ROOT / "data" / "research" / "paper")
        return {
            "status": str(raw.get("status") or "NOT_REGISTERED"),
            "valid_ledgers": int(raw.get("valid_count") or 0),
            "invalid_ledgers": int(raw.get("invalid_count") or 0),
            "qualification_blocker": str(raw.get("qualification_blocker") or ""),
        }
    except Exception:
        return {
            "status": "INVALID_FAIL_CLOSED",
            "valid_ledgers": 0,
            "invalid_ledgers": 1,
            "qualification_blocker": "Paper-research evidence could not be verified.",
        }


def _steward_status() -> dict[str, Any]:
    """Return a compact, secret-free view of the in-engine improvement agent.

    The launchd job is only a wake-up mechanism.  The saved cycle receipt is
    authoritative for whether ThesisForge itself made a provider call; the
    globally configured chat provider must never be used to imply that the
    scheduled improvement cycle used AI.
    """

    def next_scheduled_at(raw: Mapping[str, Any]) -> str | None:
        cadence = raw.get("cadence") if isinstance(raw.get("cadence"), Mapping) else {}
        interval = cadence.get("interval_hours")
        try:
            interval_hours = float(interval)
        except (TypeError, ValueError):
            return None
        cycle = raw.get("cycle") if isinstance(raw.get("cycle"), Mapping) else {}
        anchor = cycle.get("last_completed_at") or raw.get("generated_at")
        try:
            stamp = datetime.fromisoformat(str(anchor).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
        if stamp.tzinfo is None or interval_hours <= 0:
            return None
        return (stamp + timedelta(hours=interval_hours)).astimezone(timezone.utc).isoformat()

    def gap_rows(values: Any) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for value in values if isinstance(values, list) else []:
            if isinstance(value, Mapping):
                rows.append(
                    {
                        "title": str(
                            value.get("title")
                            or value.get("gap")
                            or value.get("category")
                            or value.get("subject")
                            or value.get("kind")
                            or "Unresolved evidence gap"
                        ),
                        "detail": str(
                            value.get("reason")
                            or value.get("detail")
                            or value.get("status")
                            or "No detail recorded."
                        ),
                    }
                )
            elif value:
                rows.append({"title": str(value), "detail": "Recorded by the latest engine cycle."})
        return rows[:12]

    def non_negative_int(value: Any) -> int | None:
        """Parse saved counters without turning malformed state into a claim."""
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return None
        return parsed if parsed >= 0 else None

    try:
        from src.supervisor.improvement_steward import improvement_steward_status
        from src.supervisor.continuous_improvement import improvement_status

        raw = improvement_steward_status()
        try:
            cycle_runtime = improvement_status()
        except Exception:
            cycle_runtime = {}
        cycle = raw.get("cycle") if isinstance(raw.get("cycle"), Mapping) else {}
        cadence = raw.get("cadence") if isinstance(raw.get("cadence"), Mapping) else {}
        engine = raw.get("engine_agent") if isinstance(raw.get("engine_agent"), Mapping) else {}
        knowledge = raw.get("knowledge_state") if isinstance(raw.get("knowledge_state"), Mapping) else {}
        raw_receipt = raw.get("cycle_receipt")
        runtime_receipt = cycle_runtime.get("cycle_receipt")
        if isinstance(raw_receipt, Mapping):
            receipt = raw_receipt
            receipt_verified = raw.get("cycle_receipt_verified") is True
        elif isinstance(runtime_receipt, Mapping):
            receipt = runtime_receipt
            receipt_verified = cycle_runtime.get("cycle_receipt_verified") is True
        else:
            receipt = {}
            receipt_verified = False
        receipt_provider = (
            receipt.get("provider") if isinstance(receipt.get("provider"), Mapping) else {}
        )
        execution = raw.get("execution_receipt") if isinstance(raw.get("execution_receipt"), Mapping) else {}
        authority = raw.get("authority") if isinstance(raw.get("authority"), Mapping) else {}
        goal_alignment = raw.get("goal_alignment") if isinstance(raw.get("goal_alignment"), Mapping) else {}
        recorded_provider_calls = non_negative_int(engine.get("provider_calls"))
        receipt_provider_calls = non_negative_int(receipt_provider.get("calls"))
        execution_provider_calls = (
            non_negative_int(execution.get("provider_calls")) if execution else None
        )
        recorded_max_provider_calls = non_negative_int(engine.get("max_provider_calls"))
        recorded_requested_provider = str(engine.get("requested_provider") or "")
        recorded_effective_provider = str(engine.get("effective_provider") or "")
        recorded_requested_model = engine.get("requested_model")
        receipt_effective_provider = str(receipt_provider.get("effective") or "")
        receipt_requested_provider = str(receipt_provider.get("requested") or "")
        recorded_effective_model = engine.get("effective_model")
        receipt_requested_model = receipt_provider.get("requested_model")
        receipt_effective_model = receipt_provider.get("effective_model")
        provider_receipt_matches = (
            receipt_verified
            and receipt.get("process_owner") == "thesisforge_engine_agent"
            and receipt.get("codex_automation_used") is False
            and engine.get("process_owner") == "thesisforge_engine_agent"
            and engine.get("codex_automation_used") is False
            and receipt_provider.get("attempted") is True
            and engine.get("provider_attempted") is True
            and receipt_provider.get("ai_call_occurred") is True
            and engine.get("ai_call_occurred") is True
            and receipt_provider_calls == recorded_provider_calls
            and receipt_provider_calls == 1
            and recorded_max_provider_calls == 1
            and (execution_provider_calls is None or execution_provider_calls == 1)
            and bool(recorded_requested_provider)
            and receipt_requested_provider == recorded_requested_provider
            and bool(recorded_effective_provider)
            and receipt_effective_provider == recorded_effective_provider
            and receipt_requested_model == recorded_requested_model
            and receipt_effective_model == recorded_effective_model
            and receipt_provider.get("fallback_reason") == engine.get("fallback_reason")
        )
        ai_call_occurred = provider_receipt_matches
        provider_calls = 1 if provider_receipt_matches else 0
        usage = engine.get("usage") if isinstance(engine.get("usage"), Mapping) else {}
        safe_usage = {
            key: usage[key]
            for key in (
                "calls",
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "estimated_usd",
            )
            if key in usage and isinstance(usage[key], (int, float, str))
        } if provider_receipt_matches else {}
        queue = []
        for row in raw.get("improvement_queue") or []:
            if not isinstance(row, Mapping):
                continue
            queue.append(
                {
                    "title": str(row.get("title") or "Review improvement"),
                    "priority": str(row.get("priority") or "P2"),
                    "reason": str(row.get("reason") or "No reason recorded."),
                    "acceptance_test": str(row.get("acceptance_test") or "No acceptance test recorded."),
                    "owner_action": str(row.get("owner_action") or "Human review required."),
                    "requires_human_approval": row.get("requires_human_approval") is not False,
                    "approval_state": str(row.get("approval_state") or "pending_human_review"),
                    "material_mutation": row.get("material_mutation") is True,
                    "auto_apply": False,
                }
            )
        recorded_jobs = [str(value) for value in cycle.get("recorded_jobs") or [] if value]
        attention_jobs = []
        for row in cycle.get("attention_jobs") or []:
            if isinstance(row, Mapping):
                attention_jobs.append(
                    {
                        "job": str(row.get("job") or "unknown_job"),
                        "status": str(row.get("status") or "unknown"),
                    }
                )
        knowledge_gaps = gap_rows(knowledge.get("gaps"))
        evidence_gaps = gap_rows(raw.get("evidence_gaps"))
        return {
            "status": str(raw.get("status") or "UNKNOWN"),
            "generated_at": raw.get("generated_at"),
            "identity": {
                "name": str((raw.get("bot") or {}).get("name") or "NEXUS"),
                "title": str(
                    (raw.get("bot") or {}).get("title")
                    or "Continuous Improvement Steward"
                ),
                "workplace": str((raw.get("bot") or {}).get("workplace") or "Upgrade Foundry"),
            },
            "mission": str(
                raw.get("mission")
                or "Audit the research system and propose bounded, verifiable improvements."
            ),
            "scheduler": {
                "mechanism": str(cadence.get("scheduler") or "external scheduler"),
                "role": "wakeup_only",
                "interval_hours": cadence.get("interval_hours"),
                "next_scheduled_at": next_scheduled_at(raw),
            },
            "engine_agent": {
                "process_owner": str(engine.get("process_owner") or "thesisforge_engine_agent"),
                "codex_automation_used": False,
                "requested_provider": str(engine.get("requested_provider") or "rules"),
                "effective_provider": str(
                    recorded_effective_provider
                    if ai_call_occurred
                    else (
                        engine.get("effective_provider")
                        if engine.get("effective_provider") in {"rules", "local_deterministic"}
                        else "unverified"
                    )
                ),
                "requested_model": engine.get("requested_model"),
                "effective_model": recorded_effective_model if ai_call_occurred else None,
                "mode": "configured_ai" if ai_call_occurred else "rules_fallback",
                "ai_call_occurred": ai_call_occurred,
                "provider_calls": provider_calls,
                "recorded_provider_calls": recorded_provider_calls or 0,
                "max_provider_calls": recorded_max_provider_calls or 0,
                "fallback_reason": (
                    engine.get("fallback_reason")
                    if ai_call_occurred
                    else engine.get("fallback_reason")
                    or (
                        "The saved provider metadata does not match a verified cycle receipt."
                        if recorded_provider_calls or engine.get("ai_call_occurred") is True
                        else "No verified model call is recorded for this cycle."
                    )
                ),
                "usage": safe_usage,
                "started_at": engine.get("started_at") or cycle.get("started_at"),
                "completed_at": engine.get("completed_at") or cycle.get("last_completed_at"),
                "status": str(engine.get("status") or cycle.get("status") or "not_run"),
            },
            "cycle": {
                "status": str(cycle.get("status") or "not_run"),
                "started_at": cycle.get("started_at"),
                "last_completed_at": cycle.get("last_completed_at"),
                "recorded_jobs": recorded_jobs,
                "attention_jobs": attention_jobs,
            },
            "knowledge_state": {
                "schema_version": knowledge.get("schema_version"),
                "expected_pack_schema": knowledge.get("expected_pack_schema"),
                "validation_status": str(knowledge.get("validation_status") or "NOT_EVALUATED"),
                "candidate_version": knowledge.get("candidate_version"),
                "pack_sha256": knowledge.get("pack_sha256"),
                "registry_sha256": knowledge.get("registry_sha256"),
                "activated": knowledge.get("activated") is True,
                "ingestion_performed": knowledge.get("ingestion_performed") is True,
                "gaps": knowledge_gaps,
            },
            "evidence_gaps": evidence_gaps,
            "goal_progress": {
                "observed": int(goal_alignment.get("observed_goal_count") or 0),
                "total": int(goal_alignment.get("goal_count") or 0),
                "achievement_claimed": False,
            },
            "queue": queue[:6],
            "runtime": dict(raw.get("runtime") or {}),
            "cycle_receipt": {
                "verified": receipt_verified,
                "provider_attribution_verified": provider_receipt_matches,
                "status": str(receipt.get("status") or "NOT_VERIFIED"),
                "cycle_sha256": receipt.get("cycle_sha256"),
                "knowledge_state_sha256": receipt.get("knowledge_state_sha256"),
                "process_owner": str(receipt.get("process_owner") or "thesisforge_engine_agent"),
                "codex_automation_used": False,
            },
            "approval_boundary": {
                "human_approval_required": True,
                "auto_apply": False,
                "may_auto_change_code": authority.get("may_auto_change_code") is True,
                "may_auto_change_strategy_rules": authority.get("may_auto_change_strategy_rules") is True,
                "may_install_or_adopt_providers": authority.get("may_install_or_adopt_providers") is True,
                "may_publish_or_deploy": authority.get("may_publish_or_deploy") is True,
                "may_place_orders": authority.get("may_place_orders") is True,
            },
            "limitations": [str(value) for value in raw.get("limitations") or [] if value][:8],
        }
    except Exception:
        return {
            "status": "UNAVAILABLE",
            "generated_at": None,
            "identity": {"name": "NEXUS", "title": "Continuous Improvement Steward"},
            "queue": [],
            "runtime": {},
            "engine_agent": {
                "process_owner": "thesisforge_engine_agent",
                "codex_automation_used": False,
                "mode": "rules_fallback",
                "ai_call_occurred": False,
                "provider_calls": 0,
                "fallback_reason": "The saved improvement report is unavailable.",
            },
            "approval_boundary": {"human_approval_required": True, "auto_apply": False},
        }


def _authority() -> dict[str, bool]:
    return {
        "research_only": True,
        "human_approval_required": True,
        "broker_connection": False,
        "credential_storage": False,
        "automated_execution": False,
        "system_order_authority": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


@router.get("/app", response_class=HTMLResponse)
@router.get("/research/app", response_class=HTMLResponse)
def standalone_page() -> str:
    return UI_PATH.read_text(encoding="utf-8")


@router.get("/service-worker.js", include_in_schema=False)
def standalone_service_worker() -> FileResponse:
    return FileResponse(
        STATIC_ROOT / "service-worker.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/app", "Cache-Control": "no-cache"},
    )


@router.get("/api/standalone/status")
def standalone_status(ticker: str = Query(default="QQQ", max_length=10)) -> dict[str, Any]:
    sym = _clean_ticker(ticker)
    evidence = _verified_status(sym)
    paper = _paper_status(sym)
    steward = _steward_status()
    runtime = _runtime_capability()
    provider = _provider_status()
    return {
        "schema_version": "thesisforge_standalone_status_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ticker": sym,
        "status": evidence["status"],
        "gate_progress": {
            "passed": evidence["passed_gates"],
            "total": evidence["total_gates"],
        },
        "next_actions": evidence["next_actions"],
        "evidence": evidence,
        "paper": paper,
        "steward": steward,
        "runtime": runtime,
        "provider": provider,
        "authority": _authority(),
    }


def _normalise_agents(payload: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(payload, Mapping):
        return [], []
    raw_agents = payload.get("agents") or payload.get("workers") or []
    raw_jobs = payload.get("jobs") or payload.get("tasks") or []
    agents = []
    if isinstance(raw_agents, Mapping):
        raw_agents = [dict(value, id=key) if isinstance(value, Mapping) else {"id": key} for key, value in raw_agents.items()]
    for index, row in enumerate(raw_agents if isinstance(raw_agents, list) else []):
        if not isinstance(row, Mapping):
            continue
        status = str(row.get("status") or row.get("state") or "registered").lower()
        agents.append(
            {
                "id": str(row.get("id") or row.get("name") or f"agent-{index + 1}"),
                "name": str(row.get("name") or row.get("id") or "Specialist"),
                "role": str(row.get("role") or row.get("title") or row.get("mission") or "Research specialist"),
                "department": str(row.get("department") or "Research"),
                "status": status,
                "current_job": str(row.get("current_job") or row.get("task") or ""),
                "activity_verified": row.get("activity_verified") is True,
            }
        )
    jobs = []
    for index, row in enumerate(raw_jobs if isinstance(raw_jobs, list) else []):
        if not isinstance(row, Mapping):
            continue
        jobs.append(
            {
                "id": str(row.get("id") or row.get("job_id") or f"job-{index + 1}"),
                "title": str(row.get("title") or row.get("task") or row.get("goal") or "Untitled job"),
                "agent": str(row.get("agent") or row.get("agent_id") or row.get("assigned_role") or "Unassigned"),
                "status": str(row.get("status") or row.get("state") or "queued").lower(),
                "updated_at": row.get("updated_at"),
            }
        )
    return agents[:200], jobs[:200]


async def _read_runtime_snapshot(
    runtime: ModuleType | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None, dict[str, Any]]:
    if runtime is None:
        return [], [], None, {}
    for name in ("get_runtime_snapshot", "runtime_snapshot", "get_agents_status"):
        function = getattr(runtime, name, None)
        if not callable(function):
            continue
        try:
            result = function()
            if inspect.isawaitable(result):
                result = await result
            agents, jobs = _normalise_agents(result)
            snapshot = dict(result) if isinstance(result, Mapping) else {}
            return agents, jobs, name, snapshot
        except Exception:
            return [], [], name, {}
    registry = getattr(runtime, "SPECIALISTS", None) or getattr(runtime, "AGENTS", None)
    if isinstance(registry, Mapping):
        agents = [
            {
                "id": str(key),
                "name": str(getattr(value, "name", key)),
                "role": "Registered research specialist",
                "department": "Research",
                "status": "registered",
                "current_job": "",
                "activity_verified": False,
            }
            for key, value in list(registry.items())[:200]
        ]
        return agents, [], "registry", {}
    return [], [], None, {}


@router.get("/api/standalone/agents")
async def standalone_agents() -> dict[str, Any]:
    runtime = _resolve_runtime()
    capability = _runtime_capability(runtime)
    agents, jobs, snapshot_source, snapshot = await _read_runtime_snapshot(runtime)
    # A durable working/review row can outlive a crashed process. Only the
    # runtime's in-memory activity registry may animate a worker as active.
    raw_departments = snapshot.get("departments") or {}
    departments = [
        {"name": str(name), "registered": int(count)}
        for name, count in raw_departments.items()
        if isinstance(name, str) and isinstance(count, int) and count >= 0
    ] if isinstance(raw_departments, Mapping) else []
    registered = int(snapshot.get("registered_agent_count") or len(agents))
    queued_jobs = (
        int(snapshot["job_counts"].get("queued") or 0)
        if isinstance(snapshot.get("job_counts"), Mapping)
        else sum(row["status"] == "queued" for row in jobs)
    )
    working = sum(
        row["status"] in {"working", "running", "active"}
        and row["activity_verified"] is True
        for row in agents
    )
    if agents:
        truth_note = "Movement is shown only for agents whose runtime activity is explicitly verified."
    elif departments:
        truth_note = (
            f"{registered} roles are registered across {len(departments)} departments. "
            "Worker-level activity is unavailable, so no movement is simulated."
        )
    else:
        truth_note = "No live orchestration snapshot is available. No agent activity is being simulated."
    return {
        "schema_version": "thesisforge_standalone_agents_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime": capability,
        "snapshot_source": snapshot_source,
        "agents": agents,
        "jobs": jobs,
        "departments": departments,
        "counts": {
            "registered": registered,
            "working": working,
            "queued_jobs": queued_jobs,
        },
        "truth_note": truth_note,
        "steward": _steward_status(),
        "authority": _authority(),
    }


async def _invoke_nexus(runtime: ModuleType, question: str, ticker: str) -> Any:
    ask = getattr(runtime, "ask_nexus", None)
    if not callable(ask):
        raise RuntimeError("ask_nexus is unavailable")
    signature = inspect.signature(ask)
    kwargs: dict[str, Any] = {}
    if "ticker" in signature.parameters:
        kwargs["ticker"] = ticker
    if "root" in signature.parameters:
        kwargs["root"] = ROOT
    result = ask(question, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


@router.post("/api/standalone/chat")
async def standalone_chat(body: NexusQuestion, request: Request) -> JSONResponse:
    _same_origin(request)
    ticker = _clean_ticker(body.ticker)
    runtime = _resolve_runtime()
    capability = _runtime_capability(runtime)
    if runtime is None or capability["chat_available"] is not True:
        return JSONResponse(
            {
                "status": "AI_UNAVAILABLE",
                "answer": None,
                "message": capability["message"],
                "ticker": ticker,
                "simulated": False,
                "authority": _authority(),
            },
            status_code=503,
        )
    try:
        raw = await _invoke_nexus(runtime, body.question.strip(), ticker)
    except Exception as exc:  # Provider SDKs expose different unavailable/error classes.
        failure, status_code = _provider_error_response(exc)
        return JSONResponse(
            {
                **failure,
                "answer": None,
                "ticker": ticker,
                "simulated": False,
                "authority": _authority(),
            },
            status_code=status_code,
        )

    if isinstance(raw, Mapping):
        answer = raw.get("answer") or raw.get("summary") or raw.get("message") or raw.get("output")
        ai_call_occurred = raw.get("ai_call_occurred") is True
        metadata = {
            "run_id": raw.get("run_id") or raw.get("job_id"),
            "model": raw.get("model"),
            "provider": raw.get("provider"),
            "mode": raw.get("mode") or ("ai" if ai_call_occurred else "rules_only"),
            "ai_call_occurred": ai_call_occurred,
            "delegations": raw.get("delegations") or raw.get("delegated_agent_ids") or [],
            "evidence": raw.get("evidence") or [],
            "suggested_actions": raw.get("suggested_actions") or [],
            "limitations": raw.get("limitations") or [],
        }
    else:
        answer = raw if isinstance(raw, str) else None
        metadata = {
            "run_id": None,
            "model": None,
            "provider": None,
            "mode": "rules_only",
            "ai_call_occurred": False,
            "delegations": [],
            "evidence": [],
            "suggested_actions": [],
            "limitations": [],
        }
    if not answer:
        return JSONResponse(
            {
                "status": "AI_INVALID_RESPONSE",
                "answer": None,
                "message": "The configured runtime returned no usable answer.",
                "ticker": ticker,
                "simulated": False,
                "authority": _authority(),
            },
            status_code=502,
        )
    return JSONResponse(
        {
            "status": "OK" if metadata["ai_call_occurred"] else "RULES_ONLY",
            "answer": str(answer),
            "ticker": ticker,
            "simulated": False,
            **metadata,
            "authority": _authority(),
        }
    )


__all__ = ["router"]
