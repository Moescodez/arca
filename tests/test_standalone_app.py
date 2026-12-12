"""Focused tests for the minimal standalone ThesisForge shell."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from src.app import standalone_routes as routes


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        routes,
        "_verified_status",
        lambda ticker: {
            "status": "NOT_READY",
            "passed_gates": 5,
            "total_gates": 44,
            "receipt_verified": True,
            "next_actions": ["Collect prospective evidence."],
            "sources": [
                {
                    "path": f"data/research/companies/{ticker}/strategy_backtests.json",
                    "sha256": "a" * 64,
                    "verification": "path-bound local receipt",
                }
            ],
            "limitations": ["Holdout evidence is insufficient."],
            "context_sha256": "b" * 64,
            "order_flow_status": "PARTIAL_PROXY_ONLY",
            "prospective_status": "NOT_REGISTERED",
            "prospective_status_scope": "receipt_bound_exact_canonical_strategy",
            "prospective_strategy_version": "strategy-v1",
            "prospective_source_manifest_sha256": "c" * 64,
            "prospective_inventory_status": "valid_local_chains",
        },
    )
    monkeypatch.setattr(
        routes,
        "_paper_status",
        lambda ticker: {
            "status": "NOT_REGISTERED",
            "valid_ledgers": 0,
            "invalid_ledgers": 0,
            "qualification_blocker": "Paper research has not started.",
        },
    )
    monkeypatch.setattr(
        routes,
        "_steward_status",
        lambda: {"status": "READY", "generated_at": None, "queue": [], "runtime": {}},
    )
    monkeypatch.setattr(
        routes,
        "_provider_status",
        lambda: {
            "status": "RULES_ONLY",
            "available": False,
            "provider": "rules",
            "model_aliases": [],
            "budget_configured": False,
        },
    )
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_app_is_four_surface_accessible_shell(client):
    page = client.get("/app")
    alias = client.get("/research/app")
    assert page.status_code == alias.status_code == 200
    assert page.text.count('class="nav-item') == 4
    for surface in ("nexus", "now", "village", "evidence"):
        assert f'id="{surface}"' in page.text
        assert f'data-view="{surface}"' in page.text
    assert 'aria-live="polite"' in page.text
    assert 'standalone_app.css' in page.text
    assert 'standalone_app.js' in page.text
    assert 'manifest.webmanifest' in page.text
    assert 'class="avatar forge-avatar"' in page.text
    assert '/static/forge-vp-avatar.png' in page.text
    assert 'id="improvement-steward"' in page.text
    assert 'IN-ENGINE IMPROVEMENT AGENT' in page.text
    assert 'Codex is not the recurring worker' in page.text
    assert 'Proposals awaiting you' in page.text
    assert 'Knowledge &amp; evidence gaps' in page.text
    assert 'place order' not in page.text.lower()


def test_status_is_compact_and_never_grants_authority(client, monkeypatch):
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: None)
    response = client.get("/api/standalone/status?ticker=qqq")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ticker"] == "QQQ"
    assert payload["status"] == "NOT_READY"
    assert payload["gate_progress"] == {"passed": 5, "total": 44}
    assert payload["runtime"]["status"] == "NOT_INSTALLED"
    assert payload["authority"]["research_only"] is True
    assert payload["authority"]["system_order_authority"] is False
    assert payload["authority"]["evaluation_account_authorized"] is False
    assert payload["authority"]["live_trading_authorized"] is False
    assert client.get("/api/standalone/status?ticker=../bad").status_code == 422


def test_steward_status_exposes_engine_owned_ai_receipt_and_human_boundary(monkeypatch):
    from src.supervisor import improvement_steward

    raw = {
        "status": "needs_review",
        "generated_at": "2026-10-23T20:00:00+00:00",
        "bot": {"name": "NEXUS", "title": "Continuous Improvement Steward", "workplace": "Upgrade Foundry"},
        "mission": "Audit and propose bounded improvements.",
        "cadence": {
            "interval_hours": 4,
            "scheduler": "macOS launchd com.thesisiq.auto-improve",
        },
        "cycle": {
            "status": "needs_review",
            "started_at": "2026-10-23T19:55:00+00:00",
            "last_completed_at": "2026-10-23T20:00:00+00:00",
            "recorded_jobs": ["evaluations", "knowledge_review"],
            "attention_jobs": [{"job": "knowledge_review", "status": "needs_review"}],
        },
        "engine_agent": {
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "requested_provider": "google_genai_sdk",
            "effective_provider": "google_genai_sdk",
            "requested_model": "gemini-3.5-flash-lite",
            "effective_model": "gemini-3.5-flash-lite",
            "mode": "configured_ai",
            "provider_attempted": True,
            "ai_call_occurred": True,
            "provider_calls": 1,
            "max_provider_calls": 1,
            "fallback_reason": None,
            "usage": {"calls": 1, "total_tokens": 1234, "api_key": "must-not-leak"},
            "status": "completed",
        },
        "knowledge_state": {
            "schema_version": "knowledge_state_1",
            "validation_status": "needs_review",
            "candidate_version": "candidate-7",
            "pack_sha256": "a" * 64,
            "activated": False,
            "ingestion_performed": False,
            "gaps": [{"title": "Order-flow source", "reason": "No L2 feed is connected."}],
        },
        "evidence_gaps": [{"title": "Prospective sample", "detail": "Need 30 eligible sessions."}],
        "goal_alignment": {"observed_goal_count": 6, "goal_count": 6},
        "improvement_queue": [
            {
                "title": "Evaluate a knowledge candidate",
                "priority": "P1",
                "reason": "A validated candidate is available.",
                "acceptance_test": "Frozen evals pass.",
                "owner_action": "Approve or reject activation.",
                "requires_human_approval": True,
                "approval_state": "pending_human_review",
                "material_mutation": True,
                "auto_apply": True,
            }
        ],
        "authority": {
            "may_auto_change_code": False,
            "may_auto_change_strategy_rules": False,
            "may_install_or_adopt_providers": False,
            "may_publish_or_deploy": False,
            "may_place_orders": False,
        },
        "cycle_receipt_verified": True,
        "cycle_receipt": {
            "status": "verified",
            "cycle_sha256": "b" * 64,
            "knowledge_state_sha256": "c" * 64,
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "provider": {
                "requested": "google_genai_sdk",
                "effective": "google_genai_sdk",
                "requested_model": "gemini-3.5-flash-lite",
                "effective_model": "gemini-3.5-flash-lite",
                "attempted": True,
                "ai_call_occurred": True,
                "calls": 1,
                "fallback_reason": None,
            },
        },
    }
    monkeypatch.setattr(improvement_steward, "improvement_steward_status", lambda: raw)

    payload = routes._steward_status()

    assert payload["engine_agent"]["mode"] == "configured_ai"
    assert payload["engine_agent"]["ai_call_occurred"] is True
    assert payload["engine_agent"]["effective_provider"] == "google_genai_sdk"
    assert payload["engine_agent"]["provider_calls"] == 1
    assert payload["engine_agent"]["fallback_reason"] is None
    assert payload["engine_agent"]["usage"] == {"calls": 1, "total_tokens": 1234}
    assert payload["engine_agent"]["codex_automation_used"] is False
    assert payload["scheduler"]["role"] == "wakeup_only"
    assert payload["scheduler"]["next_scheduled_at"] == "2026-10-24T00:00:00+00:00"
    assert payload["cycle_receipt"]["verified"] is True
    assert payload["cycle_receipt"]["provider_attribution_verified"] is True
    assert payload["knowledge_state"]["activated"] is False
    assert payload["queue"][0]["auto_apply"] is False
    assert payload["queue"][0]["requires_human_approval"] is True
    assert payload["approval_boundary"]["human_approval_required"] is True
    assert payload["approval_boundary"]["may_auto_change_code"] is False
    assert "must-not-leak" not in json.dumps(payload)


def test_steward_status_fails_closed_when_verified_receipt_disagrees_with_engine(monkeypatch):
    from src.supervisor import improvement_steward

    raw = {
        "status": "completed",
        "engine_agent": {
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "requested_provider": "google_genai_sdk",
            "effective_provider": "google_genai_sdk",
            "requested_model": "gemini-3.5-flash-lite",
            "effective_model": "gemini-3.5-flash-lite",
            "provider_attempted": True,
            "ai_call_occurred": True,
            "provider_calls": 1,
            "max_provider_calls": 1,
            "fallback_reason": None,
            "usage": {"calls": 1, "total_tokens": 987},
        },
        "cycle_receipt_verified": True,
        "cycle_receipt": {
            "status": "completed",
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "provider": {
                "requested": "google_genai_sdk",
                "effective": "google_genai_sdk",
                "requested_model": "gemini-3.5-flash-lite",
                "effective_model": "different-model",
                "attempted": True,
                "ai_call_occurred": True,
                "calls": 1,
                "fallback_reason": None,
            },
        },
    }
    monkeypatch.setattr(improvement_steward, "improvement_steward_status", lambda: raw)

    payload = routes._steward_status()

    assert payload["engine_agent"]["mode"] == "rules_fallback"
    assert payload["engine_agent"]["ai_call_occurred"] is False
    assert payload["engine_agent"]["provider_calls"] == 0
    assert payload["engine_agent"]["recorded_provider_calls"] == 1
    assert payload["engine_agent"]["effective_provider"] == "unverified"
    assert payload["engine_agent"]["effective_model"] is None
    assert payload["engine_agent"]["usage"] == {}
    assert payload["cycle_receipt"]["verified"] is True
    assert payload["cycle_receipt"]["provider_attribution_verified"] is False


def test_steward_status_does_not_mix_an_unverified_report_receipt_with_runtime(monkeypatch):
    from src.supervisor import continuous_improvement, improvement_steward

    provider = {
        "requested": "google_genai_sdk",
        "effective": "google_genai_sdk",
        "requested_model": "gemini-3.5-flash-lite",
        "effective_model": "gemini-3.5-flash-lite",
        "attempted": True,
        "ai_call_occurred": True,
        "calls": 1,
        "fallback_reason": None,
    }
    raw = {
        "engine_agent": {
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "requested_provider": provider["requested"],
            "effective_provider": provider["effective"],
            "requested_model": provider["requested_model"],
            "effective_model": provider["effective_model"],
            "provider_attempted": True,
            "ai_call_occurred": True,
            "provider_calls": 1,
            "max_provider_calls": 1,
            "fallback_reason": None,
        },
        "cycle_receipt_verified": False,
        "cycle_receipt": {
            "process_owner": "thesisforge_engine_agent",
            "codex_automation_used": False,
            "provider": provider,
        },
    }
    monkeypatch.setattr(improvement_steward, "improvement_steward_status", lambda: raw)
    monkeypatch.setattr(
        continuous_improvement,
        "improvement_status",
        lambda: {
            "cycle_receipt_verified": True,
            "cycle_receipt": {
                "process_owner": "thesisforge_engine_agent",
                "codex_automation_used": False,
                "provider": provider,
            },
        },
    )

    payload = routes._steward_status()

    assert payload["engine_agent"]["ai_call_occurred"] is False
    assert payload["engine_agent"]["effective_provider"] == "unverified"
    assert payload["cycle_receipt"]["verified"] is False
    assert payload["cycle_receipt"]["provider_attribution_verified"] is False


def test_steward_status_never_labels_configured_provider_as_used_without_call(monkeypatch):
    from src.supervisor import improvement_steward

    monkeypatch.setattr(
        improvement_steward,
        "improvement_steward_status",
        lambda: {
            "status": "monitoring",
            "cadence": {"interval_hours": 4},
            "cycle": {"status": "completed"},
            "engine_agent": {
                "requested_provider": "google_genai_sdk",
                "effective_provider": "rules",
                "mode": "configured_ai",
                "ai_call_occurred": False,
                "provider_calls": 0,
                "fallback_reason": "Provider budget was unavailable.",
            },
        },
    )

    payload = routes._steward_status()

    assert payload["engine_agent"]["mode"] == "rules_fallback"
    assert payload["engine_agent"]["ai_call_occurred"] is False
    assert payload["engine_agent"]["effective_provider"] == "rules"
    assert payload["engine_agent"]["fallback_reason"] == "Provider budget was unavailable."
    assert payload["engine_agent"]["codex_automation_used"] is False


def test_live_status_uses_exact_strategy_prospective_result_not_inventory() -> None:
    payload = routes._verified_status("QQQ")

    assert payload["prospective_status"] == "STALE_STRATEGY"
    assert payload["prospective_status_scope"] == (
        "receipt_bound_exact_canonical_strategy"
    )
    assert payload["prospective_inventory_status"] == "valid_local_chains"
    assert payload["prospective_source_manifest_sha256"]
    assert payload["prospective_status"] != payload["prospective_inventory_status"]


def test_chat_fails_visibly_without_runtime_and_never_fakes_answer(client, monkeypatch):
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: None)
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "What next?"},
    )
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "AI_UNAVAILABLE"
    assert payload["answer"] is None
    assert payload["simulated"] is False
    assert payload["authority"]["system_order_authority"] is False


def test_chat_requires_same_origin_header(client, monkeypatch):
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: None)
    body = {"ticker": "QQQ", "question": "What next?"}
    assert client.post("/api/standalone/chat", json=body).status_code == 403
    assert client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1", "sec-fetch-site": "cross-site"},
        json=body,
    ).status_code == 403


def test_remote_chat_requires_real_application_authentication(monkeypatch):
    request = Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/standalone/chat",
            "raw_path": b"/api/standalone/chat",
            "query_string": b"",
            "headers": [(b"x-thesisforge-request", b"1")],
            "client": ("192.168.1.25", 50123),
            "server": ("192.168.1.10", 8001),
        }
    )
    monkeypatch.setattr(routes, "auth_enabled", lambda: False)
    with pytest.raises(HTTPException, match="authentication"):
        routes._same_origin(request)

    monkeypatch.setattr(routes, "auth_enabled", lambda: True)
    routes._same_origin(request)


def test_chat_delegates_to_connected_nexus_runtime(client, monkeypatch):
    calls = []

    async def ask_nexus(question, *, ticker):
        calls.append((question, ticker))
        return {
            "answer": "Collect the missing prospective evidence.",
            "run_id": "run-1",
            "model": "configured-model",
            "ai_call_occurred": True,
            "delegations": ["validation-manager"],
        }

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "amd", "question": "What is missing?"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert calls == [("What is missing?", "AMD")]
    assert payload["status"] == "OK"
    assert payload["ai_call_occurred"] is True
    assert payload["answer"] == "Collect the missing prospective evidence."
    assert payload["simulated"] is False
    assert payload["authority"]["automated_execution"] is False


def test_chat_labels_deterministic_fallback_as_rules_only(client, monkeypatch):
    async def ask_nexus(question, *, ticker):
        return {
            "answer": "The verified gate remains closed.",
            "mode": "deterministic_local",
            "ai_call_occurred": False,
            "provider": "rules",
        }

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "Is the gate open?"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "RULES_ONLY"
    assert response.json()["ai_call_occurred"] is False
    assert response.json()["simulated"] is False


def test_chat_surfaces_exhausted_openai_credits_without_faking_an_answer(client, monkeypatch):
    async def ask_nexus(*_args, **_kwargs):
        raise RuntimeError("429 insufficient_quota credit_balance_exhausted")

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "Talk to me"},
    )

    assert response.status_code == 402
    assert response.json()["status"] == "AI_CREDITS_REQUIRED"
    assert response.json()["answer"] is None
    assert "credits" in response.json()["message"].lower()
    assert response.json()["simulated"] is False


def test_chat_surfaces_exhausted_gemini_quota_without_faking_an_answer(client, monkeypatch):
    async def ask_nexus(*_args, **_kwargs):
        # The runtime intentionally sanitizes raw Google SDK diagnostics.
        raise RuntimeError("Google Gemini SDK call failed: ClientError")

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    monkeypatch.setattr(
        routes,
        "_provider_status",
        lambda: {
            "status": "QUOTA_EXHAUSTED",
            "available": False,
            "provider": "google_genai_sdk",
            "diagnostic": "Google Gemini API quota is exhausted.",
        },
    )
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "Talk to me"},
    )

    payload = response.json()
    assert response.status_code == 429
    assert payload["status"] == "AI_QUOTA_EXHAUSTED"
    assert payload["diagnostic"] == "GEMINI_QUOTA_EXHAUSTED"
    assert payload["provider"] == "google_genai_sdk"
    assert "gemini" in payload["message"].lower()
    assert payload["help_url"].endswith("/rate-limits")
    assert payload["answer"] is None
    assert payload["simulated"] is False


def test_chat_surfaces_local_provider_budget_as_rate_limit(client, monkeypatch):
    async def ask_nexus(*_args, **_kwargs):
        from src.orchestration.models import RateLimitExceeded

        raise RateLimitExceeded(
            "Google Gemini call blocked by the local daily budget: daily_call_limit_reached"
        )

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "Talk to me"},
    )

    assert response.status_code == 429
    assert response.json()["status"] == "AI_LOCAL_BUDGET_REACHED"
    assert response.json()["diagnostic"] == "LOCAL_AI_BUDGET_REACHED"
    assert response.json()["answer"] is None


def test_chat_surfaces_invalid_gemini_key_with_ai_studio_help(client, monkeypatch):
    async def ask_nexus(*_args, **_kwargs):
        raise RuntimeError("Gemini API key is missing")

    monkeypatch.setattr(routes, "_resolve_runtime", lambda: SimpleNamespace(ask_nexus=ask_nexus))
    monkeypatch.setattr(
        routes,
        "_provider_status",
        lambda: {
            "status": "PROVIDER_UNAVAILABLE",
            "available": False,
            "provider": "google_genai_sdk",
            "diagnostic": "Gemini API key is missing.",
        },
    )
    response = client.post(
        "/api/standalone/chat",
        headers={"X-ThesisForge-Request": "1"},
        json={"ticker": "QQQ", "question": "Talk to me"},
    )

    payload = response.json()
    assert response.status_code == 503
    assert payload["status"] == "AI_AUTHENTICATION_FAILED"
    assert payload["diagnostic"] == "GEMINI_AUTHENTICATION_FAILED"
    assert payload["help_url"] == "https://aistudio.google.com/app/apikey"
    assert payload["answer"] is None
    assert payload["simulated"] is False


def test_provider_status_preserves_gemini_runtime_diagnostics(monkeypatch):
    runtime = SimpleNamespace(
        orchestration_provider_status=lambda: {
            "status": "CONFIGURED_NOT_VERIFIED",
            "available": False,
            "provider": "google_genai_sdk",
            "model": "gemini-2.5-flash",
            "diagnostic": "No successful call has completed yet.",
            "last_success_at": None,
            "last_failure_at": "2026-10-20T12:00:00+00:00",
            "call_performed": False,
        }
    )
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: runtime)

    payload = routes._provider_status()

    assert payload["status"] == "CONFIGURED_NOT_VERIFIED"
    assert payload["available"] is False
    assert payload["provider"] == "google_genai_sdk"
    assert payload["model"] == "gemini-2.5-flash"
    assert payload["diagnostic"] == "No successful call has completed yet."
    assert payload["last_failure_at"] == "2026-10-20T12:00:00+00:00"
    assert payload["call_performed"] is False


def test_village_reports_only_runtime_snapshot_activity(client, monkeypatch):
    async def snapshot():
        return {
            "agents": [
                {
                    "id": "vwap",
                    "name": "Vega",
                    "role": "VWAP analyst",
                    "department": "Technicals",
                    "status": "working",
                    "current_job": "Audit QQQ VWAP evidence",
                    "activity_verified": True,
                },
                {"id": "rsi", "name": "Rin", "status": "registered"},
            ],
            "jobs": [{"id": "job-1", "title": "Audit VWAP", "agent": "vwap", "status": "queued"}],
        }

    runtime = SimpleNamespace(ask_nexus=lambda message: message, get_runtime_snapshot=snapshot)
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: runtime)
    payload = client.get("/api/standalone/agents").json()
    assert payload["counts"] == {"registered": 2, "working": 1, "queued_jobs": 1}
    assert payload["agents"][0]["activity_verified"] is True
    assert payload["agents"][1]["activity_verified"] is False
    assert payload["steward"]["status"] == "READY"
    assert payload["authority"]["broker_connection"] is False


def test_village_is_empty_not_simulated_when_runtime_missing(client, monkeypatch):
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: None)
    payload = client.get("/api/standalone/agents").json()
    assert payload["agents"] == []
    assert payload["jobs"] == []
    assert payload["counts"]["working"] == 0
    assert "No agent activity is being simulated" in payload["truth_note"]


def test_village_summarises_large_catalog_without_inventing_workers(client, monkeypatch):
    runtime = SimpleNamespace(
        ask_nexus=lambda message: message,
        get_runtime_snapshot=lambda: {
            "registered_agent_count": 102,
            "departments": {"Technical Analytics": 12, "Risk and Reliability": 10},
            "job_counts": {"queued": 3},
        },
    )
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: runtime)
    payload = client.get("/api/standalone/agents").json()
    assert payload["counts"] == {"registered": 102, "working": 0, "queued_jobs": 3}
    assert len(payload["departments"]) == 2
    assert payload["agents"] == []
    assert "no movement is simulated" in payload["truth_note"]


def test_village_does_not_animate_a_stale_durable_assignment(client, monkeypatch):
    runtime = SimpleNamespace(
        ask_nexus=lambda message: message,
        get_runtime_snapshot=lambda: {
            "registered_agent_count": 1,
            "departments": {"Executive Orchestration": 1},
            "agents": [
                {
                    "id": "nexus_vp",
                    "name": "NEXUS",
                    "department": "Executive Orchestration",
                    "mission": "Own the bounded final research response.",
                }
            ],
            "jobs": [
                {
                    "job_id": "job-1",
                    "goal": "Audit QQQ evidence",
                    "status": "working",
                    "assigned_role": "nexus_vp",
                }
            ],
        },
    )
    monkeypatch.setattr(routes, "_resolve_runtime", lambda: runtime)
    payload = client.get("/api/standalone/agents").json()
    assert payload["counts"]["working"] == 0
    assert payload["agents"][0]["status"] == "registered"
    assert payload["agents"][0]["activity_verified"] is False


def test_service_worker_is_app_scoped_and_manifest_is_installable(client):
    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert worker.headers["service-worker-allowed"] == "/app"
    assert "startsWith('/api/')" in worker.text
    assert "request.method !== 'GET'" in worker.text
    assert "key.startsWith(CACHE_PREFIX)" in worker.text
    assert "url.pathname === '/app'" in worker.text
    assert "`${CACHE_PREFIX}v5`" in worker.text
    assert "/static/standalone_app.css?v=5" in worker.text
    assert "/static/standalone_app.js?v=5" in worker.text
    assert "/static/forge-vp-avatar.png" in worker.text
    assert "/static/nexus-improvement-steward.png" in worker.text
    shell = (routes.STATIC_ROOT / "standalone_app.js").read_text()
    assert "registration.unregister()" in shell

    manifest = json.loads((routes.STATIC_ROOT / "manifest.webmanifest").read_text())
    assert manifest["start_url"] == "/app"
    assert manifest["scope"] == "/app"
    assert manifest["display"] == "standalone"
    assert len(manifest["icons"]) >= 2
