"""TERMINAL-6 — supervisor deployment awareness."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]


def run_supervisor_deployment_status() -> Dict[str, Any]:
    from src.app.auth import run_auth_check
    from src.app.deployment_health import run_deployment_health
    from src.app.docker_check import run_docker_check
    from src.app.scheduler import get_scheduler_status
    from src.app.storage import run_storage_check

    health = run_deployment_health()
    docker = run_docker_check()
    auth = run_auth_check()
    storage = run_storage_check()
    scheduler = get_scheduler_status()

    required_docs = [
        "docs/PRIVATE_DEPLOYMENT_RUNBOOK.md",
        "docs/DEPLOYMENT_PLAN.md",
        "deploy/README.md",
        ".env.example",
    ]
    missing_docs = [d for d in required_docs if not (ROOT / d).exists()]
    ci_present = (ROOT / ".github" / "workflows" / "ci.yml").exists()

    blockers: List[str] = list(health.get("blockers") or [])
    if missing_docs:
        blockers.append(f"Missing docs: {', '.join(missing_docs)}")
    if not ci_present:
        blockers.append("CI workflow missing")

    if blockers:
        label = "BLOCKED"
    elif health.get("health_label") == "DEGRADED":
        label = "DEGRADED"
    else:
        label = "DEPLOYMENT_READY"

    return {
        "title": "Supervisor Deployment Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "deployment_label": label,
        "auth_configured": auth.get("password_configured") if auth.get("auth_enabled") else "disabled",
        "auth_enabled": auth.get("auth_enabled"),
        "storage_status": storage.get("status"),
        "health_endpoints": health.get("health_endpoints"),
        "docker_files_present": docker.get("status") != "FAIL",
        "ci_present": ci_present,
        "docs_present": not missing_docs,
        "scheduler_enabled": scheduler.get("enabled"),
        "deployment_blockers": blockers,
        "research_only": True,
    }


def format_supervisor_deployment_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🚀 SUPERVISOR DEPLOYMENT — {report.get('deployment_label')}",
        f"  Auth: {'enabled' if report.get('auth_enabled') else 'disabled (local default)'}",
        f"  Storage: {report.get('storage_status')}",
        f"  Docker files: {report.get('docker_files_present')}",
        f"  CI: {report.get('ci_present')}",
        f"  Scheduler: {'enabled' if report.get('scheduler_enabled') else 'disabled'}",
    ]
    if report.get("deployment_blockers"):
        lines.append("  Blockers:")
        for b in report["deployment_blockers"]:
            lines.append(f"    • {b}")
    return "\n".join(lines)
