"""TERMINAL-5 — supervisor deployment and demo readiness awareness."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]

REQUIRED_DOCS = (
    "docs/PORTFOLIO_DEMO.md",
    "docs/LOCAL_RUNBOOK.md",
    "docs/DEPLOYMENT_PLAN.md",
    "docs/SCREENSHOT_GUIDE.md",
    "README.md",
)


def _missing_docs() -> List[str]:
    missing = []
    for rel in REQUIRED_DOCS:
        if not (ROOT / rel).exists():
            missing.append(rel)
    return missing


def run_supervisor_app_status() -> Dict[str, Any]:
    from src.app.demo_mode import run_demo_mode
    from src.app.env_check import run_env_check
    from src.app.server_check import run_launch_check, run_route_audit, run_server_check

    env = run_env_check()
    server = run_server_check()
    launch = run_launch_check()
    routes = run_route_audit()
    missing_docs = _missing_docs()

    blockers: List[str] = []
    if env.get("overall_status") == "FAIL":
        blockers.append("Environment check failed")
    if server.get("overall_status") == "FAIL":
        blockers.append("Server check failed")
    if not launch.get("launch_ready"):
        blockers.extend(launch.get("blockers") or [])
    if missing_docs:
        blockers.append(f"Missing docs: {', '.join(missing_docs)}")

    if blockers:
        deployment_label = "BLOCKED"
    elif env.get("overall_status") == "WARNING" or routes.get("overall_status") == "WARNING":
        deployment_label = "DEGRADED"
    else:
        deployment_label = "LAUNCH_READY"

    return {
        "title": "Supervisor App Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "deployment_label": deployment_label,
        "launch_readiness": launch.get("launch_ready"),
        "env_check_status": env.get("overall_status"),
        "server_check_status": server.get("overall_status"),
        "route_audit_status": routes.get("overall_status"),
        "deployment_blockers": blockers,
        "missing_docs": missing_docs,
        "pr_readiness_note": "Run app-readiness-report and ship-mode-status for PR gate",
        "research_only": True,
    }


def run_supervisor_demo_status() -> Dict[str, Any]:
    from src.app.demo_mode import run_demo_mode

    demo = run_demo_mode(safe=True)
    missing_docs = _missing_docs()

    return {
        "title": "Supervisor Demo Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "demo_label": demo.get("demo_label"),
        "demo_report_paths": demo.get("report_paths"),
        "screenshot_routes": demo.get("screenshot_routes"),
        "route_audit_status": demo.get("route_audit_status"),
        "blockers": demo.get("blockers") or [],
        "missing_docs": missing_docs,
        "research_only": True,
    }


def format_supervisor_app_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🧭 SUPERVISOR APP STATUS — {report.get('deployment_label')}",
        f"  Launch ready: {report.get('launch_readiness')}",
        f"  Env: {report.get('env_check_status')} | Server: {report.get('server_check_status')} | Routes: {report.get('route_audit_status')}",
    ]
    if report.get("deployment_blockers"):
        lines.append("  Blockers:")
        for b in report["deployment_blockers"]:
            lines.append(f"    • {b}")
    return "\n".join(lines)
