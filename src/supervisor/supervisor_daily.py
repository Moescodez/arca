"""SUPERVISOR1 — daily safe operations pass (no heavy full-cycle)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from src.supervisor.project_memory import append_decision_log
from src.supervisor.supervisor_plan import build_action_plan, format_supervisor_plan_console
from src.supervisor.supervisor_review import format_supervisor_review_console, run_supervisor_review
from src.supervisor.supervisor_state import format_supervisor_status_console, run_supervisor_status


def run_supervisor_daily(*, safe: bool = True) -> Dict[str, Any]:
    """Run lightweight daily ops — never auto full-cycle."""
    steps: List[Dict[str, Any]] = []

    def _run(name: str, fn) -> Any:
        try:
            result = fn()
            steps.append({"step": name, "status": "ok"})
            return result
        except Exception as exc:
            steps.append({"step": name, "status": "error", "error": str(exc)[:200]})
            return None

    _run("system-check", _system_check)
    _run("source-health-check", _source_health)
    _run("readiness-report", _readiness)
    _run("blocker-report", _blocker)
    _run("dashboard-audit", _dashboard_audit)

    review = _run("supervisor-review", lambda: run_supervisor_review(latest=True))
    status = _run("supervisor-status", lambda: run_supervisor_status(persist=True))
    plan = build_action_plan(status) if status else build_action_plan()

    payload = {
        "title": "ThesisIQ Supervisor Daily",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "safe_mode": safe,
        "steps": steps,
        "supervisor_status": status,
        "supervisor_review": review,
        "action_plan": plan,
        "skipped": ["full-cycle-run (explicit request only)"],
        "research_only": True,
    }
    append_decision_log({"type": "supervisor_daily", "steps_ok": sum(1 for s in steps if s.get("status") == "ok")})
    return payload


def _system_check():
    from src.app.system_health import run_system_check as _run

    return _run(live_data_probe=False, live_scan_smoke=False, run_unit_tests=False, quick=True)


def _source_health():
    from src.data.source_health_check import run_source_health_check, write_source_health_check

    payload = run_source_health_check()
    write_source_health_check(payload)
    return payload


def _readiness():
    from src.research.readiness_score import run_readiness_report

    return run_readiness_report()


def _blocker():
    from src.app.blocker_report import run_blocker_report

    return run_blocker_report(latest=True)


def _dashboard_audit():
    from src.app.dashboard_audit import run_dashboard_audit

    return run_dashboard_audit()


def format_supervisor_daily_console(payload: Dict[str, Any]) -> str:
    lines = ["", f"☀️ Supervisor Daily — {payload.get('generated_at')}"]
    for step in payload.get("steps") or []:
        flag = "✅" if step.get("status") == "ok" else "❌"
        lines.append(f"   {flag} {step.get('step')}")
        if step.get("error"):
            lines.append(f"      {step['error'][:100]}")
    status = payload.get("supervisor_status") or {}
    if status:
        lines.append(format_supervisor_status_console(status))
    review = payload.get("supervisor_review") or {}
    if review:
        lines.append(format_supervisor_review_console(review))
    plan = payload.get("action_plan") or {}
    if plan:
        lines.append(format_supervisor_plan_console(plan))
    lines.append("   Skipped heavy full-cycle — use full-cycle-run explicitly if needed")
    return "\n".join(lines)


def write_supervisor_build_report(test_results: Dict[str, Any] | None = None) -> Dict[str, str]:
    import json
    from pathlib import Path

    from configs.supervisor import REPORTS_DIR

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    plan = build_action_plan()
    sample_proposals = []
    try:
        from src.supervisor.upgrade_proposals import list_upgrade_proposals

        sample_proposals = list_upgrade_proposals()[:3]
    except Exception:
        pass

    payload = {
        "title": "SUPERVISOR1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "commands_added": [
            "supervisor-status",
            "supervisor-review",
            "supervisor-plan",
            "supervisor-queue",
            "supervisor-daily",
            "ai-upgrade-scout",
            "supervisor-proposals",
            "supervisor-proposal-create",
            "supervisor-proposal-approve",
            "implementation-gate",
            "ship-mode-status",
        ],
        "supervisor_state_design": "data/supervisor/*.json + decision_log.jsonl",
        "dashboard_status": "/research panel + /research/supervisor route",
        "tests": test_results or {},
        "sample_plan": plan,
        "sample_proposals": sample_proposals,
        "safety_guardrails": [
            "No auto-implement",
            "Implementation gate requires approved proposal + clean git",
            "Broker execution permanently blocked",
            "No evidence gate override",
        ],
        "next_recommended_step": "python main.py supervisor-daily --safe",
        "research_only": True,
    }
    json_path = REPORTS_DIR / f"supervisor1_build_report_{ts}.json"
    md_path = REPORTS_DIR / f"supervisor1_build_report_{ts}.md"
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(
        f"# SUPERVISOR1 Build Report\n\n"
        f"Commands: {', '.join(payload['commands_added'])}\n\n"
        f"Next: `{payload['next_recommended_step']}`\n",
        encoding="utf-8",
    )
    return {"json": str(json_path), "markdown": str(md_path)}
