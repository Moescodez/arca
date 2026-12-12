"""Maintenance regressions: leases, truthful outcomes, backoff and AI invariants."""
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

import pytest

from src.supervisor import capability_watch as watch
from src.supervisor import continuous_improvement as ci
from src.supervisor import improvement_steward as steward
from src.supervisor import repair_history as history
from src.supervisor.improvement_store import maintenance_lease, read_state, write_state

NOW = datetime(2026, 10, 11, 22, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolate_state(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "HISTORY_PATH", tmp_path / "repair_history.json")
    monkeypatch.setattr(watch, "WATCH_PATH", tmp_path / "watch.json")
    monkeypatch.setattr(ci, "STATE_PATH", tmp_path / "continuous.json")
    monkeypatch.setattr(ci, "SUPERVISOR_DATA_DIR", tmp_path)
    monkeypatch.setattr(ci, "RECEIPT_PATH", tmp_path / "continuous_receipt.json")
    monkeypatch.setattr(ci, "RECEIPT_HISTORY_DIR", tmp_path / "receipt_history")
    monkeypatch.setattr(steward, "REPORT_PATH", tmp_path / "improvement_steward.json")
    monkeypatch.setattr(steward, "AGENT_RUNTIME_PATH", tmp_path / "agent_runtime.sqlite3")

    def rules_only_review(report, *, now=None, allow_provider=False):
        report["engine_agent"].update(
            process_owner="thesisforge_engine_agent",
            codex_automation_used=False,
            requested_provider="local",
            effective_provider="local_deterministic",
            mode="rules_fallback",
            provider_attempted=False,
            ai_call_occurred=False,
            provider_calls=0,
            fallback_reason="test_rules_only",
            status="completed_rules_fallback",
        )
        return report

    monkeypatch.setattr(steward, "run_engine_agent_review", rules_only_review)


def test_cross_process_lease_rejects_duplicate(tmp_path):
    import subprocess
    import sys

    lock = tmp_path / "lease.lock"
    with maintenance_lease(lock) as acquired:
        assert acquired
        script = "from pathlib import Path; from src.supervisor.improvement_store import maintenance_lease\nwith maintenance_lease(Path(__import__('sys').argv[1])) as ok: print(ok)"
        result = subprocess.run([sys.executable, "-c", script, str(lock)], capture_output=True, text=True, check=True)
        assert result.stdout.strip() == "False"
    with maintenance_lease(lock) as acquired:
        assert acquired


def test_backoff_escalates_and_verified_repair_resets():
    queue = [{"ticker": "AMD", "gap": "news", "priority": 6}]
    action = {"ticker": "AMD", "gap": "news", "status": "partial", "verification": "unresolved"}
    history.record_repair(action, now=NOW)
    ready, deferred = history.eligible_actions(queue, now=NOW + timedelta(hours=1))
    assert not ready and deferred[0]["retry_after"]
    assert history.eligible_actions(queue, now=NOW + timedelta(hours=4))[0]
    history.record_repair(action, now=NOW + timedelta(hours=4))
    history.record_repair(action, now=NOW + timedelta(hours=12))
    assert read_state(history.HISTORY_PATH)["actions"]["AMD:news"]["needs_review"]
    history.record_repair({**action, "status": "ok", "verification": "resolved"}, now=NOW + timedelta(hours=28))
    assert history.eligible_actions(queue, now=NOW + timedelta(hours=28))[0]
    assert not read_state(history.HISTORY_PATH)["actions"]["AMD:news"]["needs_review"]


def test_dry_run_never_changes_retry_state():
    history.record_repair({"ticker": "AMD", "gap": "news", "status": "planned", "dry_run": True})
    assert not history.HISTORY_PATH.exists()


def test_official_watch_baseline_changes_and_failure_preserves_hash():
    first = watch.check_capabilities(now=NOW, fetcher=lambda url: "baseline content")
    assert first["status"] == "ok" and not first["pending_changes"]
    with patch.object(watch, "fetch_release_text", side_effect=AssertionError("not due")):
        assert not watch.check_capabilities(now=NOW + timedelta(days=1))["check_performed"]
    changed = watch.check_capabilities(now=NOW + timedelta(days=7), fetcher=lambda url: "new release content")
    assert len(changed["pending_changes"]) == 3
    assert not changed["auto_implement"]
    old_hash = changed["sources"]["openai"]["content_hash"]
    def fail(url):
        raise RuntimeError("secret must not be persisted")
    failed = watch.check_capabilities(force=True, now=NOW + timedelta(days=8), fetcher=fail)
    assert failed["status"] == "partial"
    assert failed["sources"]["openai"]["content_hash"] == old_hash
    assert "secret" not in str(failed)
    assert len(failed["pending_changes"]) == 3


def test_watch_rejects_arbitrary_network_target():
    with pytest.raises(ValueError, match="allowlist"):
        watch.fetch_release_text("http://localhost:8000")


def test_cycle_records_no_improvement_and_isolates_failed_scout():
    from src.supervisor import auto_improver
    from src.supervisor import evidence_freshness
    from src.ai import research_evals
    from src.research import prospective_validation
    from src.research import reliability_audit
    from src.research import relationship_audit

    with patch.object(research_evals, "run_contract_evals", return_value={"status": "pass", "case_count": 7, "passed_count": 7}), \
         patch.object(watch, "check_capabilities", side_effect=RuntimeError("fail")), \
         patch.object(auto_improver, "run_improvement_once", return_value={"pre_scan_gap_total": 2, "post_scan_gap_total": 2, "actions_taken": [{"status": "partial"}]}), \
         patch.object(evidence_freshness, "audit_evidence_freshness", return_value={"status": "needs_review", "ticker_count": 1, "current_count": 0}), \
         patch.object(prospective_validation, "observe_registered_candidates", return_value={"status": "ok", "candidate_count": 1, "abstentions_recorded": 0, "orders_placed": 0}), \
         patch.object(prospective_validation, "audit_prospective_ledgers", return_value={"status": "valid_local_chains", "manifest_count": 1, "valid_chain_count": 1, "candidates": []}), \
         patch.object(relationship_audit, "audit_relationship_cycle", return_value={"status": "DESCRIPTIVE_ONLY", "target_count": 1, "completed_target_count": 1, "excluded_target_count": 0, "provider_calls": 0, "orders_placed": 0}), \
         patch.object(reliability_audit, "audit_registered_reliability", return_value={"status": "NOT_READY", "candidate_count": 1, "verified_receipt_count": 1, "eval_ready_research_evidence_count": 0}):
        result = ci.run_continuous_improvement(tickers=["AMD"])
    assert result["status"] == "needs_review"
    assert [r["status"] for r in result["jobs"]] == ["pass", "error", "no_improvement", "needs_review", "ok", "valid_local_chains", "DESCRIPTIVE_ONLY", "NOT_READY", "needs_review"]
    assert result["jobs"][-5]["orders_placed"] == 0
    assert result["jobs"][-4]["independently_immutable"] is False
    assert result["jobs"][-3]["causality_claims"] == 0
    assert result["jobs"][-2]["live_trading_authorized"] is False
    assert result["jobs"][-1]["bot"] == "NEXUS"
    assert result["jobs"][-1]["automatic_code_changes"] == 0
    assert result["last_completed_at"]
    assert result["paid_calls"] is None
    assert result["provider_billing_status"] == "provider_authoritative_unknown"
    assert read_state(ci.STATE_PATH)["stage"] == "idle"
    steward_report = read_state(steward.REPORT_PATH)
    assert steward_report["cycle"]["status"] == "needs_review"
    assert steward_report["cycle"]["last_completed_at"] == result["last_completed_at"]
    assert ci.verify_cycle_receipt(result) is True
    assert result["cycle_receipt"]["process_owner"] == "thesisforge_engine_agent"
    assert result["cycle_receipt"]["codex_automation_used"] is False
    assert result["cycle_receipt"]["steward_output_sha256"]
    assert result["cycle_receipt"]["steward_config_sha256"]
    assert result["cycle_receipt"]["agent_catalog_sha256"]
    assert list(ci.RECEIPT_HISTORY_DIR.glob("*.json"))
    tampered = json.loads(json.dumps(result))
    tampered["engine_agent"]["mode"] = "forged"
    assert ci.verify_cycle_receipt(tampered) is False


def test_check_only_cycle_audits_but_never_writes_shadow_events():
    from src.supervisor import auto_improver, evidence_freshness
    from src.ai import research_evals
    from src.research import prospective_validation
    from src.research import reliability_audit
    from src.research import relationship_audit

    with patch.object(research_evals, "run_contract_evals", return_value={"status": "pass", "case_count": 1, "passed_count": 1}), \
         patch.object(auto_improver, "resolve_cycle_tickers", return_value=["QQQ"]), \
         patch.object(evidence_freshness, "audit_evidence_freshness", return_value={"status": "current", "ticker_count": 1, "current_count": 1}), \
         patch.object(prospective_validation, "observe_registered_candidates") as observe, \
         patch.object(prospective_validation, "audit_prospective_ledgers", return_value={"status": "valid_local_chains", "manifest_count": 1, "valid_chain_count": 1, "candidates": []}), \
         patch.object(relationship_audit, "audit_relationship_cycle", return_value={"status": "DESCRIPTIVE_ONLY", "target_count": 1, "completed_target_count": 1, "excluded_target_count": 0, "provider_calls": 0, "orders_placed": 0}), \
         patch.object(reliability_audit, "audit_registered_reliability", return_value={"status": "NOT_READY", "candidate_count": 1, "verified_receipt_count": 1, "eval_ready_research_evidence_count": 0}):
        result = ci.run_continuous_improvement(
            tickers=["QQQ"],
            repair=False,
            scout=False,
        )

    observe.assert_not_called()
    assert [job["job"] for job in result["jobs"]] == [
        "evaluations",
        "evidence_freshness",
        "prospective_ledgers",
        "relationship_audit",
        "reliability_audit",
        "improvement_steward",
    ]
    assert result["status"] == "needs_review"


def test_interrupted_and_overdue_status_are_visible():
    write_state(ci.STATE_PATH, {"status": "running", "heartbeat_at": NOW.isoformat()})
    assert ci.improvement_status(now=NOW)["health"] == "interrupted"
    write_state(ci.STATE_PATH, {"status": "completed", "heartbeat_at": NOW.isoformat()})
    assert ci.improvement_status(now=NOW + timedelta(hours=7))["health"] == "overdue"


def test_corrupt_state_is_not_silently_reinitialized():
    ci.STATE_PATH.write_text("broken json")
    assert ci.improvement_status()["health"] == "needs_review"
    with pytest.raises(ValueError):
        ci.run_continuous_improvement(repair=False, scout=False)


def test_cached_chart_status_does_not_hide_stale_bars():
    from src.supervisor.evidence_freshness import daily_chart_freshness

    chart = {"status": "DATA_OK", "bars": 500, "end_timestamp": "2026-10-09T00:00:00"}
    assert daily_chart_freshness(chart, now=NOW) == "current"
    chart["end_timestamp"] = "2026-10-01T00:00:00"
    assert daily_chart_freshness(chart, now=NOW) == "stale"
    assert daily_chart_freshness({"bars": 500}, now=NOW) == "unknown"
    chart["end_timestamp"] = "2026-11-01T00:00:00"
    assert daily_chart_freshness(chart, now=NOW) == "unknown"


def test_regular_session_does_not_require_today_completed_bar():
    from src.supervisor.evidence_freshness import daily_chart_freshness

    monday = datetime(2026, 10, 12, 15, tzinfo=timezone.utc)
    chart = {"bars": 500, "end_timestamp": "2026-10-09T00:00:00"}
    assert daily_chart_freshness(chart, now=monday) == "current"


def test_present_desk_with_stale_artifact_enters_repair_queue():
    from src.supervisor.auto_improver import detect_gaps_for_ticker

    with patch("src.supervisor.auto_improver.detect_ohlcv_gap", return_value=(False, "ok")), \
         patch("src.supervisor.auto_improver.inspect_ticker_desks", return_value={"desks": [{"key": "technicals", "status": "present"}]}), \
         patch("src.research.ticker_data.load_artifact", return_value={"updated_at": "2026-06-21T00:00:00+00:00"}):
        result = detect_gaps_for_ticker("AMD", {"ticker": "AMD"})
    assert result["gaps"][0]["gap"] == "technicals"
    assert result["gaps"][0]["status"] == "stale"


def test_successful_technical_refresh_publishes_observation_time():
    from src.supervisor.auto_improver import _execute_technicals

    payload = {"timeframes": {"1D": {"status": "ok", "chart_status": "DATA_OK", "structure_label": "neutral structure"}}}
    with patch("src.research.technicals_by_timeframe.refresh_technicals", return_value=payload), \
         patch("src.supervisor.auto_improver._daily_evidence_timestamp", return_value="2026-10-09T00:00:00-04:00"), \
         patch("src.research.ticker_data.save_artifact") as save:
        result = _execute_technicals("AMD", True)
    assert result["status"] == "ok"
    artifact = save.call_args.args[2]
    assert artifact["evidence_as_of"] == "2026-10-09T00:00:00-04:00"
    assert artifact["technical_summary"] == "neutral structure"


def test_failed_technical_refresh_does_not_replace_canonical_evidence():
    from src.supervisor.auto_improver import _execute_technicals

    with patch("src.research.technicals_by_timeframe.refresh_technicals", return_value={"timeframes": {"1D": {"status": "missing", "chart_status": "INSUFFICIENT_BARS"}}}), \
         patch("src.research.ticker_data.save_artifact") as save:
        result = _execute_technicals("AMD", True)
    assert result["status"] == "partial"
    save.assert_not_called()


def test_completed_pattern_scan_with_no_match_is_not_missing():
    from src.research.analyst_inspection import _score_desk

    with patch("src.research.analyst_inspection.load_artifact", return_value={"patterns": [], "scan_completed": True, "chart_status": "DATA_OK"}):
        status, note = _score_desk("patterns", {"ticker": "AMD"})
    assert status == "present"
    assert "no patterns" in note


def test_news_refresh_writes_only_news_and_preserves_missing_results():
    from src.supervisor.auto_improver import _execute_news

    row = {"ticker": "AMD", "major_news": [{"headline": "Observed item"}], "fetched_at": "2026-10-11T22:00:00+00:00"}
    with patch("src.data.datafill.refresh_catalysts.refresh_catalysts", return_value={"tickers": [row]}), \
         patch("src.research.ticker_data.save_artifact") as save:
        result = _execute_news("AMD", True)
    assert result["status"] == "ok"
    assert save.call_count == 1 and save.call_args.args[1] == "news.json"
    row["major_news"] = []
    with patch("src.data.datafill.refresh_catalysts.refresh_catalysts", return_value={"tickers": [row]}), \
         patch("src.research.ticker_data.save_artifact") as save:
        result = _execute_news("AMD", True)
    assert result["status"] == "partial"
    save.assert_not_called()


def test_guardrail_contracts_pass_and_empty_suite_fails():
    from src.ai.research_evals import run_contract_evals

    result = run_contract_evals(persist=False)
    assert result["status"] == "pass" and result["case_count"] == 7
    assert not result["promotion_allowed"]
    assert run_contract_evals(cases=[], persist=False)["status"] == "fail"


def test_frozen_packets_are_immutable_and_redacted(tmp_path, monkeypatch):
    from src.ai import research_evals

    monkeypatch.setattr(research_evals, "SNAPSHOT_DIR", tmp_path / "packets")
    packet = {"ticker": "AMD", "evidence_gate_status": "BLOCKED", "missing_data": ["news"],
              "generated_at": "first", "sections": {"technicals": {"api_key": "sensitive"}}}
    with patch("src.ai.evidence_compiler.compile_evidence_packet", return_value=packet), \
         patch("src.research.ticker_data.load_artifact", return_value={}):
        first = research_evals.freeze_packet_cases(["AMD"])
        packet["generated_at"] = "second"
        second = research_evals.freeze_packet_cases(["AMD"])
    assert first == second
    assert first[0]["packet"]["generated_at"] == "first"
    assert "sensitive" not in str(first)
    assert len(list(research_evals.SNAPSHOT_DIR.glob("*.json"))) == 1


def test_llm_merge_cannot_remove_gate_or_missing_evidence():
    from src.ai.pipeline import _merge_llm

    base = {"ticker": "AMD", "evidence_gate_status": "BLOCKED", "missing_evidence": ["news"], "manual_review_required": True, "research_label": "Manual Review Required"}
    result = _merge_llm(base, {"ticker": "NVDA", "evidence_gate_status": "OPEN", "missing_evidence": ["other"], "manual_review_required": False, "research_label": "Strong Research Candidate"}, {"model": "candidate"})
    assert result["ticker"] == "AMD"
    assert result["evidence_gate_status"] == "BLOCKED"
    assert result["missing_evidence"] == ["news"]
    assert result["manual_review_required"]


def test_model_change_and_mode_change_invalidate_response_cache():
    from src.ai import pipeline

    packet = {"ticker": "AMD", "packet_hash": "frozen", "sections": {}, "missing_data": [], "evidence_gate_status": "OPEN"}
    with patch.object(pipeline, "load_evidence_packet", return_value=packet), \
         patch.object(pipeline, "get_cached", return_value=None) as lookup, \
         patch.object(pipeline, "set_cached"), patch.object(pipeline, "save_artifact"), \
         patch.object(pipeline, "is_llm_enabled", return_value=False):
        with patch.object(pipeline, "resolve_model_alias", return_value={"provider": "openai", "model": "one"}):
            pipeline.run_ai_research_brief("AMD", mode="rules-only")
            first = lookup.call_args.args[1]
            pipeline.run_ai_research_brief("AMD", mode="llm")
            assert lookup.call_args.args[1] != first
        with patch.object(pipeline, "resolve_model_alias", return_value={"provider": "openai", "model": "two"}):
            pipeline.run_ai_research_brief("AMD", mode="rules-only")
            assert lookup.call_args.args[1] != first


def test_legacy_enabled_flag_with_real_key_is_not_auth_failure(monkeypatch):
    from src.ai.provider_registry import get_provider_status

    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test-non-placeholder")
    assert get_provider_status()["status"] == "LLM_AVAILABLE"


def test_packet_hash_changes_when_gate_changes_and_empty_fields_are_missing():
    from src.ai.evidence_compiler import compile_evidence_packet

    with patch("src.ai.evidence_compiler.load_ticker_bundle", return_value={}), \
         patch("src.ai.evidence_compiler.load_artifact", return_value={}):
        blocked = compile_evidence_packet("AMD", record={"ticker": "AMD", "daily_risk_gate": "BLOCKED"})
        opened = compile_evidence_packet("AMD", record={"ticker": "AMD", "daily_risk_gate": "OPEN"})
        unknown = compile_evidence_packet("AMD", record={"ticker": "AMD"})
    assert blocked["packet_hash"] != opened["packet_hash"]
    assert "price_snapshot" in blocked["missing_data"]
    assert "technicals" in blocked["missing_data"]
    assert unknown["evidence_gate_status"] == "unknown"


def test_read_only_api_never_calls_providers(monkeypatch):
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    monkeypatch.setenv("THESIQ_AUTH_ENABLED", "false")
    with patch("requests.sessions.Session.request", side_effect=AssertionError("network forbidden")):
        client = TestClient(app)
        response = client.get("/api/research/improvement-status")
        steward_response = client.get("/api/research/improvement-steward")
    assert response.status_code == 200
    assert response.json()["status"] == "not_run"
    assert steward_response.status_code == 200
    assert steward_response.json()["bot"]["name"] == "NEXUS"
    assert steward_response.json()["execution_receipt"]["order_actions"] == 0
