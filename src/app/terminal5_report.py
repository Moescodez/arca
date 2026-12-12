"""TERMINAL-5 — deployment hardening final report."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _git_info() -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        for key, cmd in (
            ("branch", ["git", "branch", "--show-current"]),
            ("commit", ["git", "rev-parse", "--short", "HEAD"]),
        ):
            r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                info[key] = r.stdout.strip()
    except Exception:
        pass
    return info


def write_terminal5_report(*, pr9_merged: bool = True) -> Dict[str, Any]:
    from src.app.demo_mode import run_demo_mode
    from src.app.env_check import run_env_check
    from src.app.server_check import run_launch_check, run_route_audit, run_server_check
    from src.supervisor.app_status import run_supervisor_app_status, run_supervisor_demo_status

    env = run_env_check()
    server = run_server_check()
    routes = run_route_audit()
    launch = run_launch_check()
    demo = run_demo_mode(safe=True)
    app_status = run_supervisor_app_status()
    demo_status = run_supervisor_demo_status()

    payload: Dict[str, Any] = {
        "title": "TERMINAL-5 Deployment Hardening Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pr9_merge_status": "merged" if pr9_merged else "not_merged",
        "git": _git_info(),
        "commands_added": [
            "server-check",
            "app-health",
            "route-audit",
            "launch-check",
            "env-check",
            "launch",
            "demo-mode",
            "supervisor-app-status",
            "supervisor-demo-status",
        ],
        "app_health": {
            "env": env.get("overall_status"),
            "server": server.get("overall_status"),
            "routes": routes.get("overall_status"),
            "launch_ready": launch.get("launch_ready"),
        },
        "demo_mode": {"label": demo.get("demo_label"), "paths": demo.get("report_paths")},
        "supervisor": {
            "app_status": app_status.get("deployment_label"),
            "demo_status": demo_status.get("demo_label"),
        },
        "docs_updated": [
            "docs/PORTFOLIO_DEMO.md",
            "docs/LOCAL_RUNBOOK.md",
            "docs/DEPLOYMENT_PLAN.md",
            "docs/SCREENSHOT_GUIDE.md",
            "README.md",
        ],
        "known_limitations": [
            "Local-first app — private deployment not yet implemented",
            "No user authentication yet",
            "No background scheduler for hosted mode",
            "Live data depends on provider availability",
            "Research-only — no broker execution",
        ],
        "next_recommended_phase": "Private hosted deployment with auth and scheduled refresh jobs",
        "research_only": True,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal5_deployment_hardening_report_{ts}.json"
    md_path = REPORTS / f"terminal5_deployment_hardening_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    md = (
        f"# {payload['title']}\n\n"
        f"**Generated:** {payload['generated_at']}\n\n"
        f"**PR #9:** {payload['pr9_merge_status']}\n\n"
        f"**Branch:** {(payload.get('git') or {}).get('branch')}\n\n"
        f"## App health\n\n"
        f"- Env: {env.get('overall_status')}\n"
        f"- Server: {server.get('overall_status')}\n"
        f"- Routes: {routes.get('overall_status')}\n"
        f"- Launch ready: {launch.get('launch_ready')}\n\n"
        f"## Demo mode\n\n"
        f"- Label: {demo.get('demo_label')}\n\n"
        f"## Known limitations\n\n"
        + "\n".join(f"- {x}" for x in payload["known_limitations"])
        + "\n"
    )
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
