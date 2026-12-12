"""Supervised research maintenance using the existing four-hour launchd job."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from configs.supervisor import REPO_ROOT, SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import maintenance_lease, read_state, write_state

STATE_PATH = SUPERVISOR_DATA_DIR / "continuous_improvement.json"
RECEIPT_PATH = SUPERVISOR_DATA_DIR / "continuous_improvement_receipt.json"
RECEIPT_HISTORY_DIR = SUPERVISOR_DATA_DIR / "continuous_improvement_receipts"
MAX_CYCLE_TICKERS = 3
MAX_CYCLE_ACTIONS = 6


def _content_sha256(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def verify_cycle_receipt(state):
    receipt = state.get("cycle_receipt") if isinstance(state, dict) else None
    if not isinstance(receipt, dict):
        return False
    payload = {key: value for key, value in state.items() if key != "cycle_receipt"}
    receipt_payload = {key: value for key, value in receipt.items() if key != "receipt_sha256"}
    return (
        receipt.get("cycle_sha256") == _content_sha256(payload)
        and receipt.get("receipt_sha256") == _content_sha256(receipt_payload)
    )


def _previous_receipt_link():
    if not RECEIPT_PATH.exists():
        return None, "root"
    try:
        previous = read_state(RECEIPT_PATH)
    except (ValueError, OSError):
        return None, "previous_invalid"
    stored = previous.get("receipt_sha256")
    payload = {key: value for key, value in previous.items() if key != "receipt_sha256"}
    if (
        not stored
        and previous.get("schema_version") == "thesisforge_engine_improvement_cycle_receipt_1"
        and previous.get("cycle_sha256")
    ):
        return _content_sha256(previous), "linked_legacy_v1"
    if not stored or stored != _content_sha256(payload):
        return None, "previous_invalid"
    return stored, "linked"


def _bind_cycle_receipt(state, steward_report, *, previous_receipt_sha256, chain_status):
    payload = {key: value for key, value in state.items() if key != "cycle_receipt"}
    engine = steward_report.get("engine_agent") or {}
    knowledge = steward_report.get("knowledge_state") or {}
    receipt = {
        "schema_version": "thesisforge_engine_improvement_cycle_receipt_1",
        "cycle_sha256": _content_sha256(payload),
        "input_sha256": engine.get("input_sha256"),
        "goal_manifest_sha256": (steward_report.get("goal_alignment") or {}).get("source_sha256"),
        "knowledge_state_sha256": _content_sha256(knowledge),
        "steward_config_sha256": steward_report.get("configuration_sha256"),
        "agent_catalog_sha256": (
            hashlib.sha256((REPO_ROOT / "configs" / "agent_catalog.json").read_bytes()).hexdigest()
            if (REPO_ROOT / "configs" / "agent_catalog.json").is_file()
            else None
        ),
        "knowledge_prompt_sha256": knowledge.get("prompt_sha256"),
        "steward_output_sha256": _content_sha256(
            {
                "status": steward_report.get("status"),
                "engine_agent": steward_report.get("engine_agent"),
                "evidence_gaps": steward_report.get("evidence_gaps"),
                "knowledge_state": steward_report.get("knowledge_state"),
                "improvement_queue": steward_report.get("improvement_queue"),
                "agent_output_quarantine": steward_report.get("agent_output_quarantine"),
            }
        ),
        "status": state.get("status"),
        "started_at": state.get("started_at"),
        "completed_at": state.get("last_completed_at"),
        "process_owner": "thesisforge_engine_agent",
        "codex_automation_used": False,
        "provider": {
            "requested": engine.get("requested_provider"),
            "effective": engine.get("effective_provider"),
            "requested_model": engine.get("requested_model"),
            "effective_model": engine.get("effective_model"),
            "attempted": engine.get("provider_attempted", False),
            "ai_call_occurred": engine.get("ai_call_occurred", False),
            "calls": engine.get("provider_calls", 0),
            "fallback_reason": engine.get("fallback_reason"),
        },
        "authority_actions": dict(engine.get("authority_actions") or {}),
        "receipt_is_local_content_binding": True,
        "independent_attestation": False,
        "previous_receipt_sha256": previous_receipt_sha256,
        "receipt_chain_status": chain_status,
    }
    receipt["receipt_sha256"] = _content_sha256(receipt)
    return receipt


def _persist_receipt_history(receipt):
    stamp = str(receipt.get("started_at") or "unknown").replace(":", "").replace("+", "_")
    destination = RECEIPT_HISTORY_DIR / f"{stamp}_{str(receipt.get('receipt_sha256') or '')[:16]}.json"
    if destination.exists():
        if read_state(destination) != receipt:
            raise ValueError("Cycle receipt history collision")
        return destination
    write_state(destination, receipt)
    return destination


def improvement_status(*, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        state = read_state(STATE_PATH)
    except (ValueError, OSError):
        return {"status": "state_error", "health": "needs_review"}
    if not state:
        return {"status": "not_run", "health": "unknown"}
    try:
        stamp = datetime.fromisoformat(state["heartbeat_at"])
        if stamp.tzinfo is None or stamp > now:
            raise ValueError("Invalid maintenance timestamp")
    except (KeyError, TypeError, ValueError):
        return {"status": "state_error", "health": "needs_review"}
    age = (now - stamp).total_seconds()
    with maintenance_lease(SUPERVISOR_DATA_DIR / "continuous_improvement.lock") as available:
        running = not available
    health = "running" if running else "interrupted" if state.get("status") == "running" else "overdue" if age > 6 * 3600 else state.get("status", "unknown")
    return {**state, "health": health, "process_running": running,
            "cycle_receipt_verified": verify_cycle_receipt(state),
            "heartbeat_age_hours": round(age / 3600, 2), "expected_interval_hours": 4}


def run_continuous_improvement(*, tickers=None, universe="custom_watchlist", limit=None,
                               max_actions=6, scout=True, repair=True, provider_review=True):
    from src.ai.research_evals import run_contract_evals
    from src.supervisor.auto_improver import run_improvement_once
    from src.supervisor.capability_watch import check_capabilities
    from src.supervisor.evidence_freshness import audit_evidence_freshness
    from src.supervisor.auto_improver import resolve_cycle_tickers
    from src.research.prospective_validation import (
        audit_prospective_ledgers,
        observe_registered_candidates,
    )
    from src.research.reliability_audit import audit_registered_reliability
    from src.research.relationship_audit import audit_relationship_cycle
    from src.supervisor.improvement_steward import (
        REPORT_PATH as STEWARD_REPORT_PATH,
        build_improvement_steward_report,
        run_engine_agent_review,
    )

    with maintenance_lease(SUPERVISOR_DATA_DIR / "continuous_improvement.lock") as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "cycle_already_running"}
        previous = read_state(STATE_PATH)
        stamp = datetime.now(timezone.utc).isoformat()
        effective_limit = min(MAX_CYCLE_TICKERS, max(1, int(limit or MAX_CYCLE_TICKERS)))
        effective_actions = min(MAX_CYCLE_ACTIONS, max(0, int(max_actions)))
        state = {"started_at": stamp, "heartbeat_at": stamp, "status": "running", "stage": "evaluations",
                 "last_completed_at": previous.get("last_completed_at"), "jobs": [],
                 "research_only": True, "paid_calls": None,
                 "provider_billing_status": "provider_authoritative_unknown",
                 "auto_code_changes": False,
                 "process_owner": "thesisforge_engine_agent", "codex_automation_used": False,
                 "limits": {"max_tickers": MAX_CYCLE_TICKERS, "max_actions": MAX_CYCLE_ACTIONS,
                            "max_provider_calls": 1, "effective_ticker_limit": effective_limit,
                            "effective_action_limit": effective_actions}}
        write_state(STATE_PATH, state)
        resolved_tickers = resolve_cycle_tickers(universe, tickers, effective_limit, True)[:MAX_CYCLE_TICKERS]
        jobs = [("evaluations", lambda: run_contract_evals(tickers=resolved_tickers))]
        if scout:
            jobs.append(("capability_watch", lambda: check_capabilities()))
        if repair:
            jobs.append(("repairs", lambda: run_improvement_once(tickers=resolved_tickers, universe=universe,
                                                                limit=effective_limit, max_actions=effective_actions, safe=True)))
        jobs.append(("evidence_freshness", lambda: audit_evidence_freshness(resolved_tickers)))
        if repair:
            jobs.append(
                (
                    "prospective_shadow",
                    lambda: observe_registered_candidates(
                        recorded_at=datetime.now(timezone.utc)
                    ),
                )
            )
        jobs.append(("prospective_ledgers", audit_prospective_ledgers))
        jobs.append(
            (
                "relationship_audit",
                lambda: audit_relationship_cycle(
                    resolved_tickers,
                    as_of=datetime.now(timezone.utc).isoformat(),
                ),
            )
        )
        jobs.append(("reliability_audit", audit_registered_reliability))
        jobs.append(
            (
                "improvement_steward",
                lambda: build_improvement_steward_report(
                    state,
                    persist=False,
                ),
            )
        )
        for name, run in jobs:
            state.update(stage=name, heartbeat_at=datetime.now(timezone.utc).isoformat())
            write_state(STATE_PATH, state)
            try:
                result = run()
                if name == "repairs":
                    before, after = result.get("pre_scan_gap_total"), result.get("post_scan_gap_total")
                    improved = isinstance(before, int) and isinstance(after, int) and after < before
                    status = "improved" if improved else "no_improvement" if before is not None else result.get("status", "unverified")
                    detail = {"gaps_before": before, "gaps_after": after,
                              "actions_attempted": len(result.get("actions_taken") or []),
                              "deferred": len(result.get("actions_deferred") or []), "errors": len(result.get("errors") or [])}
                elif name == "evaluations":
                    status = result["status"]
                    detail = {"cases": result["case_count"], "passed": result["passed_count"]}
                elif name == "capability_watch":
                    status = result["status"]
                    detail = {"pending_changes": len(result.get("pending_changes") or []), "failures": result.get("failures")}
                elif name == "prospective_ledgers":
                    status = result["status"]
                    detail = {
                        "manifests": result.get("manifest_count", 0),
                        "valid_chains": result.get("valid_chain_count", 0),
                        "closed_observations": sum(
                            row.get("closed_observation_count", 0)
                            for row in result.get("candidates", [])
                        ),
                        "independently_immutable": False,
                    }
                elif name == "prospective_shadow":
                    status = result["status"]
                    detail = {
                        "candidates": result.get("candidate_count", 0),
                        "abstentions_recorded": result.get("abstentions_recorded", 0),
                        "orders_placed": result.get("orders_placed", 0),
                    }
                elif name == "relationship_audit":
                    status = result["status"]
                    detail = {
                        "targets": result.get("target_count", 0),
                        "completed": result.get("completed_target_count", 0),
                        "excluded": result.get("excluded_target_count", 0),
                        "provider_calls": result.get("provider_calls", 0),
                        "causality_claims": 0,
                        "orders_placed": result.get("orders_placed", 0),
                    }
                elif name == "reliability_audit":
                    status = result["status"]
                    detail = {
                        "candidates": result.get("candidate_count", 0),
                        "verified_receipts": result.get("verified_receipt_count", 0),
                        "eval_ready_research_evidence": result.get(
                            "eval_ready_research_evidence_count", 0
                        ),
                        "evaluation_account_authorized": False,
                        "live_trading_authorized": False,
                    }
                elif name == "improvement_steward":
                    status = result["status"]
                    detail = {
                        "bot": (result.get("bot") or {}).get("name", "NEXUS"),
                        "goals_visible": (result.get("goal_alignment") or {}).get("goal_count", 0),
                        "missing_required_jobs": len(
                            (result.get("cycle") or {}).get("missing_required_jobs") or []
                        ),
                        "queued_proposals": len(result.get("improvement_queue") or []),
                        "automatic_code_changes": 0,
                        "orders_placed": 0,
                    }
                else:
                    status = result["status"]
                    detail = {"tickers": result["ticker_count"], "current": result["current_count"]}
                state["jobs"].append({"job": name, "status": status, **detail})
            except Exception as exc:
                state["jobs"].append({"job": name, "status": "error", "error_type": type(exc).__name__})
            state["heartbeat_at"] = datetime.now(timezone.utc).isoformat()
            write_state(STATE_PATH, state)
        state.update(status="needs_review" if any(j["status"] in ("error", "fail", "partial", "no_improvement", "skipped", "needs_review", "NOT_READY", "evidence_error", "not_started") for j in state["jobs"]) else "completed",
                     stage="idle", last_completed_at=datetime.now(timezone.utc).isoformat(),
                     heartbeat_at=datetime.now(timezone.utc).isoformat())
        # The in-loop NEXUS stage sees the cycle while it is still running. Refresh
        # its saved read model after terminal timestamps/status are known. Exclude
        # its own row from steward attention analysis to avoid a self-referential
        # needs-review loop.
        try:
            final_steward = build_improvement_steward_report(state, persist=False)
            final_steward = run_engine_agent_review(
                final_steward,
                allow_provider=provider_review,
            )
            steward_job = next(
                (row for row in reversed(state["jobs"]) if row.get("job") == "improvement_steward"),
                None,
            )
            if steward_job is not None:
                steward_job.update(
                    status=final_steward["status"],
                    goals_visible=(final_steward.get("goal_alignment") or {}).get("goal_count", 0),
                    missing_required_jobs=len(
                        (final_steward.get("cycle") or {}).get("missing_required_jobs") or []
                    ),
                    queued_proposals=len(final_steward.get("improvement_queue") or []),
                    provider=final_steward.get("engine_agent", {}).get("effective_provider"),
                    ai_call_occurred=final_steward.get("engine_agent", {}).get("ai_call_occurred", False),
                    provider_calls=final_steward.get("engine_agent", {}).get("provider_calls", 0),
                )
            if final_steward.get("status") == "needs_review":
                state["status"] = "needs_review"
        except Exception as exc:
            steward_job = next(
                (row for row in reversed(state["jobs"]) if row.get("job") == "improvement_steward"),
                None,
            )
            if steward_job is not None:
                steward_job.update(status="error", error_type=type(exc).__name__)
            state["status"] = "needs_review"
            final_steward = build_improvement_steward_report(state, persist=False)
        final_steward.setdefault("cycle", {})["status"] = state["status"]
        final_steward["cycle"]["last_completed_at"] = state["last_completed_at"]
        write_state(STEWARD_REPORT_PATH, final_steward)
        state["knowledge_gaps"] = list((final_steward.get("knowledge_state") or {}).get("gaps") or [])
        state["evidence_gaps"] = list(final_steward.get("evidence_gaps") or [])
        state["engine_agent"] = dict(final_steward.get("engine_agent") or {})
        previous_receipt_sha256, chain_status = _previous_receipt_link()
        if chain_status == "previous_invalid":
            state["status"] = "needs_review"
        state["cycle_receipt"] = _bind_cycle_receipt(
            state,
            final_steward,
            previous_receipt_sha256=previous_receipt_sha256,
            chain_status=chain_status,
        )
        write_state(STATE_PATH, state)
        write_state(RECEIPT_PATH, state["cycle_receipt"])
        _persist_receipt_history(state["cycle_receipt"])
        return state
