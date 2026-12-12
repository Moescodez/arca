"""Focused contracts for the standalone 102-role research orchestrator."""
from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from src.orchestration.catalog import (
    EXPECTED_ROLE_COUNT,
    CatalogValidationError,
    catalog_by_department,
    load_agent_catalog,
)
from src.orchestration.models import ProviderResult, ProviderUnavailableError
from src.orchestration.runtime import (
    GoogleGeminiProvider,
    LocalDeterministicProvider,
    OpenAIAgentsProvider,
    StandaloneOrchestrator,
    _provider_from_environment,
    ask_nexus,
    orchestration_provider_status,
    orchestration_status,
)
from src.orchestration.task_store import TaskStore, TaskStoreError


def test_catalog_registers_exactly_102_meaningful_research_roles():
    catalog = load_agent_catalog()

    assert len(catalog.roles) == EXPECTED_ROLE_COUNT == 102
    assert len(catalog.departments) == 13
    assert catalog.nexus.role_id == "nexus_vp"
    assert catalog.nexus.final_response_owner is True
    assert catalog.nexus.may_delegate is True
    assert sum(role.final_response_owner for role in catalog.roles) == 1
    assert sum(role.continuous_improvement for role in catalog.roles) == 1
    assert catalog.get("continuous_improvement_steward").continuous_improvement is True
    assert catalog.policy.max_concurrency == 4
    assert all(len(role.capabilities) >= 2 for role in catalog.roles)
    assert sum(len(items) for items in catalog_by_department(catalog).values()) == 102
    assert catalog.authority["mode"] == "research_only"
    assert catalog.authority["may_place_or_route_orders"] is False
    assert catalog.authority["may_request_or_store_credentials"] is False


def test_catalog_fails_closed_on_count_authority_and_forbidden_tools(tmp_path):
    source = json.loads((load_agent_catalog.__globals__["DEFAULT_CATALOG_PATH"]).read_text())

    too_few = dict(source)
    too_few["roles"] = source["roles"][:-1]
    path = tmp_path / "too_few.json"
    path.write_text(json.dumps(too_few), encoding="utf-8")
    with pytest.raises(CatalogValidationError, match="exactly 102"):
        load_agent_catalog(path)

    unsafe_authority = json.loads(json.dumps(source))
    unsafe_authority["authority"]["may_place_or_route_orders"] = True
    path = tmp_path / "unsafe_authority.json"
    path.write_text(json.dumps(unsafe_authority), encoding="utf-8")
    with pytest.raises(CatalogValidationError, match="Unsafe or missing authority"):
        load_agent_catalog(path)

    unsafe_tool = json.loads(json.dumps(source))
    unsafe_tool["roles"][2]["allowed_tools"] = ["place_order_now"]
    path = tmp_path / "unsafe_tool.json"
    path.write_text(json.dumps(unsafe_tool), encoding="utf-8")
    with pytest.raises(CatalogValidationError, match="forbidden tool"):
        load_agent_catalog(path)


def test_task_store_is_wal_durable_and_approvals_never_grant_execution(tmp_path):
    database = tmp_path / "orchestration.sqlite3"
    store = TaskStore(database)
    assert store.journal_mode() == "wal"

    queued = store.create_job("Audit QQQ VWAP evidence", context={"ticker": "QQQ"})
    claimed = store.claim_job(queued["job_id"])
    assert claimed["status"] == "working"
    assert claimed["attempt_count"] == 1
    approval = store.request_approval(
        queued["job_id"], "Approve a bounded offline validation run"
    )
    decided = store.decide_approval(
        approval["approval_id"], decision="approved", decided_by="human_owner"
    )
    assert decided["decision"] == "approved"
    assert decided["grants_execution_authority"] == 0
    completed = store.complete_job(
        queued["job_id"],
        {"response_owner": "nexus_vp", "execution_authority_granted": False},
        provider="local_deterministic",
        ai_call_occurred=False,
    )
    assert completed["status"] == "completed"
    assert completed["ai_call_occurred"] is False

    reopened = TaskStore(database)
    assert reopened.get_job(queued["job_id"])["result"]["response_owner"] == "nexus_vp"
    assert reopened.status_counts() == {"completed": 1}
    metadata = reopened.recent_job_metadata(limit=1)[0]
    assert metadata["job_id"] == queued["job_id"]
    assert "context" not in metadata and "result" not in metadata
    assert [row["event_type"] for row in reopened.list_events(queued["job_id"])] == [
        "job_queued",
        "job_claimed",
        "approval_requested",
        "approval_decided",
        "job_completed",
    ]
    with pytest.raises(TaskStoreError, match="bounded research approvals"):
        reopened.request_approval(queued["job_id"], "Place order in broker account")


def test_task_store_transaction_context_closes_sqlite_connection(tmp_path):
    store = TaskStore(tmp_path / "closed-connections.sqlite3")

    with store._connect() as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        connection.execute("SELECT 1")

    # Repeated Village status polls must not consume a new pair of database
    # descriptors on every request.
    for _ in range(300):
        assert store.status_counts() == {}


def test_local_fallback_is_transparent_and_nexus_owns_final_response(tmp_path):
    runtime = StandaloneOrchestrator(tmp_path / "runtime.sqlite3")
    queued = runtime.submit_goal(
        "Review VWAP, RSI, volume, and risk for QQQ",
        context={"ticker": "QQQ", "saved_evidence_only": True},
    )
    completed = asyncio.run(runtime.run_job(queued["job_id"]))
    result = completed["result"]

    assert completed["status"] == "completed"
    assert completed["provider"] == "local_deterministic"
    assert completed["ai_call_occurred"] is False
    assert result["response_owner"] == "nexus_vp"
    assert result["provider_provenance"]["ai_call_occurred"] is False
    assert result["plan"]["plan_type"] == "deterministic_saved_context_plan"
    assert "vwap_structure_analyst" in result["plan"]["selected_role_ids"]
    assert "momentum_rsi_analyst" in result["plan"]["selected_role_ids"]
    assert result["execution_authority_granted"] is False
    assert result["authority"]["may_place_or_route_orders"] is False


class _ConcurrencyProbeProvider:
    provider_id = "test_probe"

    def __init__(self):
        self.active = 0
        self.peak = 0

    async def plan(self, **_kwargs):
        return ProviderResult(
            content={
                "selected_role_ids": [
                    "vwap_structure_analyst",
                    "momentum_rsi_analyst",
                    "relative_volume_analyst",
                    "chart_pattern_analyst",
                    "leakage_bias_auditor",
                    "macro_regime_analyst",
                    "risk_budget_analyst",
                    "adversarial_claim_reviewer",
                ]
            },
            provider=self.provider_id,
            ai_call_occurred=False,
        )

    async def run_specialist(self, *, role, **_kwargs):
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        return ProviderResult(
            content={"role_id": role.role_id, "suggested_actions": ["review evidence"]},
            provider=self.provider_id,
            ai_call_occurred=False,
        )

    async def synthesize(self, **_kwargs):
        return ProviderResult(
            content={"summary": "bounded", "suggested_actions": [], "limitations": []},
            provider=self.provider_id,
            ai_call_occurred=False,
        )


def test_specialists_are_ephemeral_and_never_exceed_concurrency_bound(tmp_path):
    provider = _ConcurrencyProbeProvider()
    runtime = StandaloneOrchestrator(
        tmp_path / "bounded.sqlite3", provider=provider, max_concurrency=3
    )
    queued = runtime.submit_goal("Run bounded research review")
    completed = asyncio.run(runtime.run_job(queued["job_id"]))

    assert completed["status"] == "completed"
    assert 1 < provider.peak <= 3
    assert completed["result"]["runtime_limits"]["max_concurrency"] == 3
    with pytest.raises(ValueError, match="between 1 and 4"):
        StandaloneOrchestrator(tmp_path / "unsafe.sqlite3", max_concurrency=5)


def test_four_slot_ceiling_is_shared_across_orchestrator_instances(tmp_path):
    async def scenario():
        provider = _ConcurrencyProbeProvider()
        first = StandaloneOrchestrator(
            tmp_path / "first.sqlite3", provider=provider, max_concurrency=4
        )
        second = StandaloneOrchestrator(
            tmp_path / "second.sqlite3", provider=provider, max_concurrency=4
        )
        first_job = first.submit_goal("First bounded review")
        second_job = second.submit_goal("Second bounded review")
        await asyncio.gather(
            first.run_job(first_job["job_id"]),
            second.run_job(second_job["job_id"]),
        )
        return provider.peak

    assert asyncio.run(scenario()) == 4


class _BlockingActivityProvider:
    provider_id = "blocking_activity_probe"

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def plan(self, **_kwargs):
        return ProviderResult(
            content={"selected_role_ids": ["vwap_structure_analyst"]},
            provider=self.provider_id,
            ai_call_occurred=False,
        )

    async def run_specialist(self, *, role, **_kwargs):
        self.started.set()
        await self.release.wait()
        return ProviderResult(
            content={"role_id": role.role_id, "suggested_actions": []},
            provider=self.provider_id,
            ai_call_occurred=False,
        )

    async def synthesize(self, **_kwargs):
        return ProviderResult(
            content={"summary": "complete", "suggested_actions": [], "limitations": []},
            provider=self.provider_id,
            ai_call_occurred=False,
        )


def test_runtime_snapshot_marks_only_current_specialist_activity(tmp_path):
    async def scenario():
        config_dir = tmp_path / "configs"
        config_dir.mkdir()
        source_catalog = load_agent_catalog.__globals__["DEFAULT_CATALOG_PATH"]
        shutil.copy2(source_catalog, config_dir / "agent_catalog.json")
        provider = _BlockingActivityProvider()
        runtime = StandaloneOrchestrator(
            tmp_path / "data/orchestration/agent_runtime.sqlite3",
            catalog=load_agent_catalog(config_dir / "agent_catalog.json"),
            provider=provider,
        )
        queued = runtime.submit_goal("Audit QQQ VWAP evidence")
        task = asyncio.create_task(runtime.run_job(queued["job_id"]))
        await asyncio.wait_for(provider.started.wait(), timeout=2)
        active = orchestration_status(root=tmp_path)
        provider.release.set()
        await task
        idle = orchestration_status(root=tmp_path)
        return active, idle

    active, idle = asyncio.run(scenario())
    active_nexus = next(row for row in active["agents"] if row["id"] == "nexus_vp")
    idle_nexus = next(row for row in idle["agents"] if row["id"] == "nexus_vp")
    active_role = next(row for row in active["agents"] if row["id"] == "vwap_structure_analyst")
    idle_role = next(row for row in idle["agents"] if row["id"] == "vwap_structure_analyst")
    assert active_nexus["status"] == "working"
    assert active_nexus["activity_verified"] is True
    assert active_nexus["current_job"] == "Audit QQQ VWAP evidence"
    assert idle_nexus["status"] == "registered"
    assert idle_nexus["activity_verified"] is False
    assert active_role["status"] == "working"
    assert active_role["activity_verified"] is True
    assert active_role["current_job"] == "Audit QQQ VWAP evidence"
    assert idle_role["status"] == "registered"
    assert idle_role["activity_verified"] is False


class _SiblingFailureProvider:
    provider_id = "sibling_failure_probe"

    def __init__(self):
        self.blocking_started = asyncio.Event()
        self.blocking_cancelled = asyncio.Event()

    async def plan(self, **_kwargs):
        return ProviderResult(
            content={
                "selected_role_ids": [
                    "vwap_structure_analyst",
                    "momentum_rsi_analyst",
                ]
            },
            provider=self.provider_id,
            ai_call_occurred=False,
        )

    async def run_specialist(self, *, role, **_kwargs):
        if role.role_id == "vwap_structure_analyst":
            await self.blocking_started.wait()
            raise RuntimeError("deliberate specialist failure")
        self.blocking_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.blocking_cancelled.set()

    async def synthesize(self, **_kwargs):
        raise AssertionError("synthesis must not run after specialist failure")


def test_specialist_failure_cancels_siblings_and_clears_activity(tmp_path):
    async def scenario():
        config_dir = tmp_path / "configs"
        config_dir.mkdir()
        source_catalog = load_agent_catalog.__globals__["DEFAULT_CATALOG_PATH"]
        shutil.copy2(source_catalog, config_dir / "agent_catalog.json")
        provider = _SiblingFailureProvider()
        runtime = StandaloneOrchestrator(
            tmp_path / "data/orchestration/agent_runtime.sqlite3",
            catalog=load_agent_catalog(config_dir / "agent_catalog.json"),
            provider=provider,
        )
        queued = runtime.submit_goal("Exercise cleanup after specialist failure")
        with pytest.raises(RuntimeError, match="deliberate specialist failure"):
            await runtime.run_job(queued["job_id"])
        assert provider.blocking_cancelled.is_set()
        return orchestration_status(root=tmp_path)

    snapshot = asyncio.run(scenario())
    assert all(row["activity_verified"] is False for row in snapshot["agents"])


def test_optional_openai_adapter_fails_visibly_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(ProviderUnavailableError, match="no AI call was attempted"):
        OpenAIAgentsProvider().check_availability()


def test_optional_gemini_adapter_fails_visibly_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    with pytest.raises(ProviderUnavailableError, match="no AI call was attempted"):
        GoogleGeminiProvider().check_availability()


def test_openai_provider_is_not_claimed_available_before_a_success(monkeypatch):
    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-sent")
    monkeypatch.setenv("THESIQ_LLM_MAX_CALLS_PER_DAY", "100000")
    monkeypatch.setattr(OpenAIAgentsProvider, "check_availability", lambda self: object())
    monkeypatch.setattr("src.orchestration.runtime._PROVIDER_LAST_SUCCESS_AT", None)

    status = orchestration_provider_status()

    assert status["status"] == "CONFIGURED_NOT_VERIFIED"
    assert status["available"] is False
    assert status["call_performed"] is False


def test_gemini_provider_is_not_claimed_available_before_a_success(monkeypatch):
    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-never-sent")
    monkeypatch.setenv("THESIQ_LLM_MAX_CALLS_PER_DAY", "100000")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(GoogleGeminiProvider, "check_availability", lambda self: object())
    monkeypatch.setattr("src.orchestration.runtime._PROVIDER_LAST_SUCCESS_AT", None)
    monkeypatch.setattr("src.orchestration.runtime._PROVIDER_LAST_SUCCESS_ID", None)
    monkeypatch.setattr("src.orchestration.runtime._PROVIDER_LAST_FAILURE", None)

    status = orchestration_provider_status()

    assert status["status"] == "CONFIGURED_NOT_VERIFIED"
    assert status["available"] is False
    assert status["provider"] == "google_genai_sdk"
    assert status["model"] == "gemini-3.5-flash"
    assert status["call_performed"] is False


def test_gemini_provider_sends_strict_contract_as_json_schema(monkeypatch):
    captured: dict[str, object] = {"models": []}

    class FakeModels:
        async def generate_content(self, **kwargs):
            captured["models"].append(kwargs["model"])
            if kwargs["model"] == "gemini-3.5-flash":
                raise RuntimeError("503 UNAVAILABLE: temporary high demand")
            captured.update(kwargs)
            return SimpleNamespace(
                parsed={
                    "selected_role_ids": [],
                    "routing_basis": None,
                    "summary": "Saved evidence remains incomplete.",
                    "known": [],
                    "inferred": [],
                    "missing": [],
                    "observations": [],
                    "inferences": [],
                    "missing_evidence": [],
                    "suggested_actions": [],
                    "limitations": ["Research only."],
                },
                usage_metadata={
                    "prompt_token_count": 10,
                    "candidates_token_count": 5,
                    "total_token_count": 15,
                },
            )

    class FakeAsyncClient:
        models = FakeModels()

        async def aclose(self):
            return None

    class FakeClient:
        def __init__(self, **_kwargs):
            self.aio = FakeAsyncClient()

    class FakeGenerateContentConfig:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    fake_sdk = SimpleNamespace(
        Client=FakeClient,
        types=SimpleNamespace(GenerateContentConfig=FakeGenerateContentConfig),
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-never-sent")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(
        "src.ai.llm_cost_control.reserve_call",
        lambda **_kwargs: (True, "OK", 0.0),
    )
    monkeypatch.setattr(
        "src.ai.llm_cost_control.settle_reserved_call",
        lambda **_kwargs: None,
    )
    provider = GoogleGeminiProvider()
    monkeypatch.setattr(provider, "check_availability", lambda: fake_sdk)

    result = asyncio.run(provider._run(load_agent_catalog().nexus, '{"task":"test"}'))

    config = captured["config"]
    assert provider.model == "gemini-3.5-flash"
    assert captured["models"] == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
    assert captured["model"] == "gemini-3.5-flash-lite"
    assert not hasattr(config, "response_schema")
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema["additionalProperties"] is False
    assert result.ai_call_occurred is True
    assert result.model == "gemini-3.5-flash-lite"
    assert result.content["summary"] == "Saved evidence remains incomplete."


def test_cost_reservation_is_atomic_and_settles_to_measured_usage(tmp_path, monkeypatch):
    from src.ai import llm_cost_control

    monkeypatch.setattr(llm_cost_control, "USAGE_FILE", tmp_path / "usage.json")
    monkeypatch.setattr(llm_cost_control, "LOCK_FILE", tmp_path / "usage.lock")
    monkeypatch.setenv("THESIQ_LLM_MAX_CALLS_PER_DAY", "1")
    monkeypatch.setenv("THESIQ_LLM_ESTIMATED_COST_PER_CALL_USD", "0.02")

    allowed, reason, reservation = llm_cost_control.reserve_call(model_alias="test")
    denied, denied_reason, _ = llm_cost_control.reserve_call(model_alias="test")
    llm_cost_control.settle_reserved_call(
        model_alias="test",
        reserved_usd=reservation,
        prompt_tokens=100,
        completion_tokens=50,
    )
    report = llm_cost_control.cost_report()

    assert (allowed, reason, reservation) == (True, "OK", 0.02)
    assert denied is False and denied_reason == "daily_call_limit_reached"
    assert report["calls_today"] == 1
    assert report["estimated_usd"] == pytest.approx(0.0002)


def test_existing_thesiq_provider_env_is_supported_with_explicit_override(monkeypatch):
    monkeypatch.delenv("THESISFORGE_AGENT_PROVIDER", raising=False)
    monkeypatch.setenv("THESIQ_LLM_ENABLED", "true")
    monkeypatch.setenv("THESIQ_LLM_PROVIDER", "openai")
    assert isinstance(_provider_from_environment(), OpenAIAgentsProvider)

    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "local")
    assert isinstance(_provider_from_environment(), LocalDeterministicProvider)

    monkeypatch.delenv("THESISFORGE_AGENT_PROVIDER", raising=False)
    monkeypatch.setenv("THESIQ_LLM_ENABLED", "false")
    assert isinstance(_provider_from_environment(), LocalDeterministicProvider)


def test_gemini_provider_aliases_and_model_override_are_supported(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-never-sent")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("THESIQ_GEMINI_MODEL", "gemini-test-model")

    for alias in (
        "gemini",
        "google",
        "google_gemini",
        "google_genai",
        "google_genai_sdk",
    ):
        monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", alias)
        provider = _provider_from_environment()
        assert isinstance(provider, GoogleGeminiProvider)
        assert provider.provider_id == "google_genai_sdk"
        assert provider.model == "gemini-test-model"


def test_valid_gemini_key_auto_enables_gemini_and_explicit_openai_still_wins(monkeypatch):
    monkeypatch.delenv("THESISFORGE_AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("THESIQ_LLM_ENABLED", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-never-sent")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-never-sent")
    assert isinstance(_provider_from_environment(), GoogleGeminiProvider)

    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "openai")
    assert isinstance(_provider_from_environment(), OpenAIAgentsProvider)

    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "local")
    assert isinstance(_provider_from_environment(), LocalDeterministicProvider)


def test_blank_explicit_provider_does_not_disable_legacy_openai_setting(monkeypatch):
    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "")
    monkeypatch.setenv("THESIQ_LLM_ENABLED", "true")
    monkeypatch.setenv("THESIQ_LLM_PROVIDER", "openai")
    assert isinstance(_provider_from_environment(), OpenAIAgentsProvider)


def test_valid_key_auto_enables_openai_unless_explicitly_disabled(monkeypatch):
    monkeypatch.delenv("THESISFORGE_AGENT_PROVIDER", raising=False)
    monkeypatch.delenv("THESIQ_LLM_ENABLED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-never-sent")
    assert isinstance(_provider_from_environment(), OpenAIAgentsProvider)

    monkeypatch.setenv("THESIQ_LLM_ENABLED", "false")
    assert isinstance(_provider_from_environment(), LocalDeterministicProvider)


def test_stable_app_api_uses_saved_context_and_reports_local_mode(tmp_path, monkeypatch):
    (tmp_path / "configs").mkdir()
    source_catalog = load_agent_catalog.__globals__["DEFAULT_CATALOG_PATH"]
    shutil.copy2(source_catalog, tmp_path / "configs" / "agent_catalog.json")
    (tmp_path / "configs" / "vp_manifest.json").write_text(
        json.dumps({"goals": ["Make research falsifiable"]}), encoding="utf-8"
    )
    monkeypatch.setenv("THESISFORGE_AGENT_PROVIDER", "local")

    response = asyncio.run(
        ask_nexus("Simplify the app and show real agent status", ticker="QQQ", root=tmp_path)
    )
    status = orchestration_status(root=tmp_path)

    assert response["status"] == "completed"
    assert response["mode"] == "standalone_research_only"
    assert response["provider"] == "local_deterministic"
    assert response["ai_call_occurred"] is False
    assert response["response_owner"] == "nexus_vp"
    assert response["research_only"] is True
    assert response["authority"] and not any(response["authority"].values())
    assert "product_simplification_designer" in response["delegated_agent_ids"]
    assert status["registered_agent_count"] == 102
    assert status["provider_call_performed"] is False
    assert status["max_concurrency"] == 4

