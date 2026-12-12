"""TERMINAL-6 — deployment health and readiness checks."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

REQUIRED_DOCS = (
    "docs/PRIVATE_DEPLOYMENT_RUNBOOK.md",
    "docs/DEPLOYMENT_PLAN.md",
    "docs/LOCAL_RUNBOOK.md",
    "docs/SAFETY_GUARDRAILS.md",
    "deploy/README.md",
    ".env.example",
    "Dockerfile",
    ".dockerignore",
)


def _pkg(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def run_deployment_health() -> Dict[str, Any]:
    from src.app.auth import run_auth_check
    from src.app.deployment_config import get_app_env
    from src.app.docker_check import run_docker_check
    from src.app.env_check import run_env_check
    from src.app.server_check import run_route_audit, verify_app_imports
    from src.app.storage import run_storage_check

    env = run_env_check()
    storage = run_storage_check()
    auth = run_auth_check()
    docker = run_docker_check()
    import_check = verify_app_imports()
    routes = run_route_audit()

    health_endpoints = {"health": False, "healthz": False, "ready": False}
    try:
        from fastapi.testclient import TestClient
        from src.webhook_server import app

        client = TestClient(app)
        for ep in health_endpoints:
            resp = client.get(f"/{ep}")
            health_endpoints[ep] = resp.status_code == 200
    except Exception:
        pass

    ready_detail: Dict[str, Any] = {}
    try:
        from fastapi.testclient import TestClient
        from src.webhook_server import app

        client = TestClient(app)
        resp = client.get("/ready")
        if resp.status_code == 200:
            ready_detail = resp.json()
    except Exception:
        ready_detail = {"error": "ready endpoint unavailable"}

    blockers: List[str] = []
    if env.get("overall_status") == "FAIL":
        blockers.append("Environment check failed")
    if storage.get("status") == "FAIL":
        blockers.append("Storage check failed")
    if auth.get("status") == "FAIL":
        blockers.append("Auth misconfigured")
    if docker.get("status") == "FAIL":
        blockers.extend(docker.get("blockers") or [])
    if import_check.get("status") == "FAIL":
        blockers.append("App import failed")
    if routes.get("overall_status") == "FAIL":
        blockers.append("Route audit failed")

    if blockers:
        label = "NOT_READY"
    elif any(
        x in ("WARNING", "FAIL")
        for x in (
            env.get("overall_status"),
            storage.get("status"),
            auth.get("status"),
            docker.get("status"),
            routes.get("overall_status"),
        )
    ):
        label = "DEGRADED"
    else:
        label = "HEALTHY"

    return {
        "title": "ThesisIQ Deployment Health",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "health_label": label,
        "app_env": get_app_env(),
        "env_check": env.get("overall_status"),
        "storage_check": storage.get("status"),
        "auth_check": auth.get("status"),
        "docker_check": docker.get("status"),
        "import_check": import_check.get("status"),
        "route_audit": routes.get("overall_status"),
        "health_endpoints": health_endpoints,
        "ready_detail": ready_detail,
        "blockers": blockers,
        "research_only": True,
    }


def run_deployment_readiness_report() -> Dict[str, Any]:
    from src.app.scheduler import get_scheduler_status
    from src.app.auth import run_auth_check
    from src.app.docker_check import run_docker_check
    from src.app.server_check import run_launch_check
    from src.app.storage import run_storage_check

    health = run_deployment_health()
    launch = run_launch_check()
    docker = run_docker_check()
    auth = run_auth_check()
    storage = run_storage_check()
    scheduler = get_scheduler_status()

    missing_docs = [d for d in REQUIRED_DOCS if not (ROOT / d).exists()]
    ci_present = (ROOT / ".github" / "workflows" / "ci.yml").exists()

    blockers: List[str] = list(health.get("blockers") or [])
    if missing_docs:
        blockers.append(f"Missing docs: {', '.join(missing_docs)}")
    if not ci_present:
        blockers.append("CI workflow missing")

    if blockers:
        readiness = "NOT_READY"
    elif missing_docs or docker.get("status") == "WARNING" or auth.get("production_auth_disabled_warning"):
        readiness = "READY_WITH_WARNINGS"
    else:
        readiness = "READY_FOR_PRIVATE_DEPLOYMENT"

    payload: Dict[str, Any] = {
        "title": "ThesisIQ Deployment Readiness Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "readiness_label": readiness,
        "deployment_health": health.get("health_label"),
        "launch_ready": launch.get("launch_ready"),
        "docker_status": docker.get("status"),
        "auth_status": auth.get("status"),
        "storage_status": storage.get("status"),
        "scheduler_enabled": scheduler.get("enabled"),
        "ci_present": ci_present,
        "docs_present": [d for d in REQUIRED_DOCS if (ROOT / d).exists()],
        "missing_docs": missing_docs,
        "blockers": blockers,
        "research_only": True,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"deployment_readiness_{ts}.json"
    md_path = REPORTS / f"deployment_readiness_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = (
        f"# {payload['title']}\n\n"
        f"**Readiness:** {readiness}\n\n"
        f"**Launch ready:** {launch.get('launch_ready')}\n\n"
        f"**Docker:** {docker.get('status')} · **Auth:** {auth.get('status')} · **Storage:** {storage.get('status')}\n\n"
    )
    if blockers:
        md += "## Blockers\n\n" + "\n".join(f"- {b}" for b in blockers) + "\n"
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload


def format_deployment_health_console(report: Dict[str, Any]) -> str:
    eps = report.get("health_endpoints") or {}
    return (
        f"\n🏥 DEPLOYMENT HEALTH — {report.get('health_label')}\n"
        f"  Env: {report.get('env_check')} | Storage: {report.get('storage_check')} | Auth: {report.get('auth_check')}\n"
        f"  Docker: {report.get('docker_check')} | Routes: {report.get('route_audit')}\n"
        f"  Endpoints: health={eps.get('health')} healthz={eps.get('healthz')} ready={eps.get('ready')}"
    )
