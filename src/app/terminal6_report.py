"""TERMINAL-6 — private deployment phase report."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_terminal6_report(*, pr11_merged: bool = True) -> Dict[str, Any]:
    from src.app.deployment_health import run_deployment_health, run_deployment_readiness_report
    from src.app.scheduler import get_scheduler_status
    from src.supervisor.deployment_status import run_supervisor_deployment_status

    readiness = run_deployment_readiness_report()
    health = run_deployment_health()
    supervisor = run_supervisor_deployment_status()
    scheduler = get_scheduler_status()

    git: Dict[str, str] = {}
    try:
        for key, cmd in (
            ("branch", ["git", "branch", "--show-current"]),
            ("commit", ["git", "rev-parse", "--short", "HEAD"]),
        ):
            r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                git[key] = r.stdout.strip()
    except Exception:
        pass

    payload: Dict[str, Any] = {
        "title": "TERMINAL-6 Private Deployment Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pr11_merge_status": "merged" if pr11_merged else "not_merged",
        "git": git,
        "commands_added": [
            "docker-check",
            "auth-check",
            "storage-check",
            "deployment-health",
            "deployment-readiness-report",
            "scheduler-status",
            "scheduler-run-once",
            "supervisor-deployment-status",
        ],
        "docker_status": readiness.get("docker_status"),
        "auth_status": readiness.get("auth_status"),
        "health_endpoints": health.get("health_endpoints"),
        "storage_status": readiness.get("storage_status"),
        "scheduler_status": "enabled" if scheduler.get("enabled") else "disabled",
        "ci_present": readiness.get("ci_present"),
        "docs_updated": readiness.get("docs_present"),
        "deployment_readiness_label": readiness.get("readiness_label"),
        "known_limitations": [
            "Actual hosting requires external Render/Fly/Railway setup",
            "No production database yet",
            "No multi-user auth",
            "Scheduler lightweight and disabled by default",
            "Live data depends on provider availability",
            "Research-only — no execution",
        ],
        "next_recommended_step": "Deploy to Render with persistent disk and THESIQ_AUTH_ENABLED=true",
        "research_only": True,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal6_private_deployment_report_{ts}.json"
    md_path = REPORTS / f"terminal6_private_deployment_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = (
        f"# {payload['title']}\n\n"
        f"**PR #11:** {payload['pr11_merge_status']}\n\n"
        f"**Readiness:** {readiness.get('readiness_label')}\n\n"
        f"**Branch:** {git.get('branch')} @ {git.get('commit')}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
