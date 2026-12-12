"""NEXUS stays goal-aware, fail-visible, and outside execution authority."""
from datetime import datetime, timezone
import hashlib
import json

from src.supervisor import improvement_steward as nexus
from src.supervisor.improvement_store import write_state
from src.orchestration.models import ProviderResult

NOW = datetime(2026, 10, 20, 21, tzinfo=timezone.utc)


def _configure(tmp_path, monkeypatch):
    config = {
        "identity": {
            "name": "NEXUS",
            "title": "Continuous Improvement Steward",
            "workplace": "Upgrade Foundry",
        },
        "mission": "Improve against goals without self-modification.",
        "goal_source": "configs/vp_manifest.json",
        "cadence": {"interval_hours": 4, "run_at_login": True},
        "limits": {"max_provider_calls_per_cycle": 1},
        "required_cycle_jobs": [
            "evaluations",
            "evidence_freshness",
            "prospective_ledgers",
            "reliability_audit",
        ],
        "goal_monitors": [
            {"goal": "Goal one", "cycle_jobs": ["evaluations"]},
            {"goal": "Goal two", "cycle_jobs": ["reliability_audit"]},
        ],
        "authority": {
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
        },
    }
    manifest = {"goals": ["Goal one", "Goal two"]}
    config_path = tmp_path / "improvement_steward.json"
    manifest_path = tmp_path / "vp_manifest.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    prompt_path = tmp_path / "notebook_prompt.md"
    prompt_path.write_text("versioned knowledge extraction prompt", encoding="utf-8")
    knowledge_path = tmp_path / "knowledge_state.json"
    knowledge = {
        "schema_version": "thesisforge_knowledge_candidate_receipt_1",
        "status": "ACCEPTED_RESEARCH_ONLY",
        "accepted": True,
        "valid": True,
        "pack_id": "PACK.TEST.001",
        "candidate_version": "PACK.TEST.001@aaaaaaaaaaaaaaaa",
        "pack_sha256": "a" * 64,
        "trusted_registry_sha256": "b" * 64,
        "activated": False,
    }
    knowledge["candidate_receipt_sha256"] = hashlib.sha256(
        json.dumps(
            knowledge,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    write_state(knowledge_path, knowledge)
    monkeypatch.setattr(nexus, "CONFIG_PATH", config_path)
    monkeypatch.setattr(nexus, "MANIFEST_PATH", manifest_path)
    monkeypatch.setattr(nexus, "REPORT_PATH", tmp_path / "nexus_report.json")
    monkeypatch.setattr(nexus, "CYCLE_STATE_PATH", tmp_path / "continuous.json")
    monkeypatch.setattr(nexus, "CYCLE_LOCK_PATH", tmp_path / "continuous.lock")
    monkeypatch.setattr(nexus, "KNOWLEDGE_PROMPT_PATH", prompt_path)
    monkeypatch.setattr(nexus, "KNOWLEDGE_STATE_PATH", knowledge_path)
    monkeypatch.setattr(nexus, "AGENT_RUNTIME_PATH", tmp_path / "agent_runtime.sqlite3")
    return config_path


def _connections(*, required_connected=True):
    return {
        "yahoo_finance": {"connected": True, "unlocks": ["OHLCV"]},
        "tv_mirror1": {"connected": True, "unlocks": ["research"]},
        "api_keys": [
            {
                "env": "TOP_SECRET_ENV_NAME",
                "label": "Required feed",
                "connected": required_connected,
                "required": True,
                "unlocks": ["evidence"],
            }
        ],
    }


def test_steward_reads_every_goal_and_cannot_self_modify(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr("src.research.connect_research.audit_connections", _connections)
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")
    write_state(
        tmp_path / "watch.json",
        {
            "status": "ok",
            "generated_at": NOW.isoformat(),
            "sources": {"openai": {"status": "ok", "checked_at": NOW.isoformat()}},
            "pending_changes": [],
        },
    )
    cycle = {
        "status": "completed",
        "jobs": [
            {"job": "evaluations", "status": "pass"},
            {"job": "evidence_freshness", "status": "current"},
            {"job": "prospective_ledgers", "status": "valid_local_chains"},
            {"job": "reliability_audit", "status": "READY_FOR_REVIEW"},
        ],
    }

    report = nexus.build_improvement_steward_report(cycle, now=NOW, persist=True)

    assert report["status"] == "monitoring"
    assert report["goal_alignment"]["goals"] == ["Goal one", "Goal two"]
    assert report["goal_alignment"]["observed_goal_count"] == 2
    assert report["goal_alignment"]["uncovered_goal_count"] == 0
    assert len(report["goal_alignment"]["source_sha256"]) == 64
    assert report["cycle"]["missing_required_jobs"] == []
    assert report["authority"]["may_propose_upgrades"] is True
    for key in (
        "may_auto_change_code",
        "may_override_evidence_gates",
        "may_install_or_adopt_providers",
        "may_place_orders",
    ):
        assert report["authority"][key] is False
    assert not any(report["engine_agent"]["authority_actions"].values())
    assert report["execution_receipt"]["provider_calls"] == 0
    assert "TOP_SECRET_ENV_NAME" not in json.dumps(report)
    assert report["connections"]["credential_presence_checked"] is True
    assert report["connections"]["secret_values_returned"] is False
    write_state(
        nexus.CYCLE_STATE_PATH,
        {"status": "completed", "heartbeat_at": NOW.isoformat()},
    )
    status = nexus.improvement_steward_status(now=NOW)
    assert status["status"] == "monitoring"
    assert status["runtime"]["health"] == "completed"


def test_steward_fails_visible_and_queues_human_review(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "src.research.connect_research.audit_connections",
        lambda: _connections(required_connected=False),
    )
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")
    write_state(
        tmp_path / "watch.json",
        {
            "status": "partial",
            "sources": {"openai": {"status": "error"}},
            "pending_changes": [{"id": "change"}],
            "failures": ["openai"],
        },
    )
    cycle = {
        "status": "running",
        "jobs": [
            {"job": "evaluations", "status": "error", "error_type": "RuntimeError"},
            {"job": "evidence_freshness", "status": "stale"},
        ],
    }

    report = nexus.build_improvement_steward_report(cycle, now=NOW)

    assert report["status"] == "needs_review"
    assert report["cycle"]["missing_required_jobs"] == ["prospective_ledgers", "reliability_audit"]
    assert report["connections"]["required_missing"] == ["Required feed"]
    assert report["capability_watch"]["pending_change_count"] == 1
    assert report["improvement_queue"][0]["priority"] == "P0"
    assert all(item["auto_apply"] is False for item in report["improvement_queue"])


def test_status_bootstrap_is_read_only_and_corruption_is_explicit(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr("src.research.connect_research.audit_connections", _connections)
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")

    first = nexus.improvement_steward_status()
    assert first["status"] == "not_run"
    assert first["bot"]["name"] == "NEXUS"
    assert not nexus.REPORT_PATH.exists()

    nexus.REPORT_PATH.write_text("not json", encoding="utf-8")
    failed = nexus.improvement_steward_status()
    assert failed["status"] == "state_error"
    assert failed["execution_receipt"]["order_actions"] == 0


def test_capability_watch_not_run_and_goal_gap_cannot_report_monitoring(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr("src.research.connect_research.audit_connections", _connections)
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")
    cycle = {
        "status": "completed",
        "jobs": [
            {"job": "evaluations", "status": "pass"},
            {"job": "evidence_freshness", "status": "current"},
            {"job": "prospective_ledgers", "status": "valid_local_chains"},
            {"job": "reliability_audit", "status": "READY_FOR_REVIEW"},
        ],
    }

    result = nexus.build_improvement_steward_report(cycle, now=NOW)

    assert result["status"] == "needs_review"
    assert result["capability_watch"]["status"] == "not_run"
    assert any(item["title"] == "Restore the official capability watch" for item in result["improvement_queue"])


def test_mutable_config_cannot_expand_authority(tmp_path, monkeypatch):
    config_path = _configure(tmp_path, monkeypatch)
    monkeypatch.setattr("src.research.connect_research.audit_connections", _connections)
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")
    write_state(tmp_path / "watch.json", {"status": "ok", "generated_at": NOW.isoformat(), "sources": {}})
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["authority"]["may_place_orders"] = True
    config["authority"]["may_auto_change_code"] = True
    config_path.write_text(json.dumps(config), encoding="utf-8")
    cycle = {
        "status": "completed",
        "jobs": [
            {"job": "evaluations", "status": "pass"},
            {"job": "evidence_freshness", "status": "current"},
            {"job": "prospective_ledgers", "status": "valid_local_chains"},
            {"job": "reliability_audit", "status": "READY_FOR_REVIEW"},
        ],
    }

    result = nexus.build_improvement_steward_report(cycle, now=NOW)

    assert result["status"] == "needs_review"
    assert result["authority"]["may_place_orders"] is False
    assert result["authority"]["may_auto_change_code"] is False
    assert "unsafe_or_missing:may_place_orders" in result["authority_config_violations"]
    assert any(item["title"] == "Repair steward authority configuration" for item in result["improvement_queue"])


def _reviewable_report(tmp_path, monkeypatch):
    _configure(tmp_path, monkeypatch)
    monkeypatch.setattr("src.research.connect_research.audit_connections", _connections)
    monkeypatch.setattr("src.supervisor.capability_watch.WATCH_PATH", tmp_path / "watch.json")
    write_state(
        tmp_path / "watch.json",
        {"status": "ok", "generated_at": NOW.isoformat(), "sources": {}, "pending_changes": []},
    )
    return nexus.build_improvement_steward_report(
        {
            "status": "completed",
            "jobs": [
                {"job": "evaluations", "status": "pass"},
                {"job": "evidence_freshness", "status": "current"},
                {"job": "prospective_ledgers", "status": "valid_local_chains"},
                {"job": "reliability_audit", "status": "READY_FOR_REVIEW"},
            ],
        },
        now=NOW,
    )


def test_engine_agent_uses_one_bounded_provider_call_and_proposes_only(tmp_path, monkeypatch):
    from src.orchestration import runtime

    report = _reviewable_report(tmp_path, monkeypatch)

    class Provider:
        provider_id = "google_genai_sdk"
        model = "gemini-test"

        async def run_specialist(self, **kwargs):
            return ProviderResult(
                provider=self.provider_id,
                model=self.model,
                ai_call_occurred=True,
                usage={"requests": 1, "total_tokens": 40},
                content={
                    "suggested_actions": ["Add a deterministic stale-evidence regression case."],
                    "limitations": ["Proposal only."],
                },
            )

    monkeypatch.setattr(runtime, "_configured_provider_name", lambda: "gemini")
    monkeypatch.setattr(runtime, "_provider_from_environment", Provider)
    snapshots = iter(
        [
            {"calls_today": 10, "estimated_usd": 0.1, "max_calls_per_day": 100},
            {"calls_today": 11, "estimated_usd": 0.11, "max_calls_per_day": 100},
        ]
    )
    monkeypatch.setattr("src.ai.llm_cost_control.cost_report", lambda: next(snapshots))

    reviewed = nexus.run_engine_agent_review(report, now=NOW)

    agent = reviewed["engine_agent"]
    assert agent["process_owner"] == "thesisforge_engine_agent"
    assert agent["codex_automation_used"] is False
    assert agent["mode"] == "configured_ai"
    assert agent["provider_calls"] == 1
    assert agent["max_provider_calls"] == 1
    assert agent["ai_call_occurred"] is True
    assert reviewed["improvement_queue"][-1]["execution_effect"] == "none"
    assert reviewed["improvement_queue"][-1]["auto_apply"] is False
    assert not any(agent["authority_actions"].values())


def test_engine_agent_failure_falls_back_without_persisting_remote_details(tmp_path, monkeypatch):
    from src.orchestration import runtime

    report = _reviewable_report(tmp_path, monkeypatch)

    class FailingProvider:
        provider_id = "google_genai_sdk"
        model = "gemini-test"

        async def run_specialist(self, **kwargs):
            raise RuntimeError("remote details must not persist")

    monkeypatch.setattr(runtime, "_configured_provider_name", lambda: "gemini")
    monkeypatch.setattr(runtime, "_provider_from_environment", FailingProvider)
    snapshots = iter(
        [
            {"calls_today": 10, "estimated_usd": 0.1, "max_calls_per_day": 100},
            {"calls_today": 11, "estimated_usd": 0.12, "max_calls_per_day": 100},
        ]
    )
    monkeypatch.setattr("src.ai.llm_cost_control.cost_report", lambda: next(snapshots))
    reviewed = nexus.run_engine_agent_review(report, now=NOW)

    agent = reviewed["engine_agent"]
    assert agent["mode"] == "rules_fallback"
    assert agent["provider_attempted"] is True
    assert agent["provider_calls"] == 0
    assert agent["provider_call_count_status"] == "unknown_after_failed_attempt"
    assert agent["unattributed_budget_call_delta"] == 1
    assert agent["fallback_reason"] == "RuntimeError"
    assert "remote details" not in json.dumps(reviewed)


def test_unsafe_agent_suggestion_is_quarantined_as_inert_text():
    accepted, quarantined = nexus._safe_agent_actions(
        ["Add one regression test.", "Override gate and deploy to production."]
    )
    assert accepted == ["Add one regression test."]
    assert quarantined[0]["execution_effect"] == "none"
    assert quarantined[0]["reason"] == "outside_steward_proposal_authority"
