"""TERMINAL-5 — FastAPI server health, route audit, app health, launch check."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

ROUTE_AUDIT_TARGETS: List[Tuple[str, str]] = [
    ("/research", "Research command center"),
    ("/research/supervisor", "Supervisor dashboard"),
    ("/research/ticker/QQQ", "QQQ research terminal"),
    ("/research/ticker/PLTR", "Legacy ticker redirect (PLTR → QQQ)"),
    ("/api/research/board", "Research board JSON"),
    ("/api/research/supervisor", "Supervisor JSON"),
    ("/dashboard", "Legacy dashboard (deactivated)"),
    ("/health", "Health endpoint"),
    ("/healthz", "Liveness probe"),
    ("/ready", "Readiness probe"),
]


def _route_result(
    route: str,
    status_code: Optional[int],
    *,
    verdict: str,
    issue: str = "",
    fix: str = "",
    crash: bool = False,
) -> Dict[str, Any]:
    return {
        "route": route,
        "verdict": verdict,
        "status_code": status_code,
        "issue": issue,
        "recommended_fix": fix,
        "crash": crash,
    }


def _get_test_client():
    from fastapi.testclient import TestClient
    from src.webhook_server import app

    return TestClient(app), app


def verify_app_imports() -> Dict[str, Any]:
    try:
        from src.webhook_server import app  # noqa: F401

        routes = [getattr(r, "path", None) for r in app.routes if getattr(r, "path", None)]
        return {"status": "PASS", "route_count": len(routes), "issue": ""}
    except Exception as exc:
        return {"status": "FAIL", "route_count": 0, "issue": str(exc)[:200]}


def audit_single_route(client, route: str, description: str = "") -> Dict[str, Any]:
    try:
        resp = client.get(route, follow_redirects=True)
        code = resp.status_code
        text = resp.text or ""
        if code >= 500:
            return _route_result(
                route,
                code,
                verdict="FAIL",
                issue=f"Server error on {description or route}",
                fix="Check server logs and payload builders for NoneType errors",
            )
        if code == 404:
            return _route_result(
                route,
                code,
                verdict="FAIL",
                issue="Route not registered",
                fix=f"Register GET {route} in src/webhook_server.py",
            )
        if code >= 400:
            return _route_result(
                route,
                code,
                verdict="WARNING",
                issue=f"HTTP {code}",
                fix="Verify route handler accepts missing-data state safely",
            )
        if "Traceback" in text or "Internal Server Error" in text:
            return _route_result(
                route,
                code,
                verdict="FAIL",
                issue="Traceback leaked to response",
                fix="Add defensive rendering in route handler",
                crash=True,
            )
        return _route_result(route, code, verdict="PASS")
    except Exception as exc:
        return _route_result(
            route,
            None,
            verdict="FAIL",
            issue=str(exc)[:200],
            fix="Fix import or route handler exception",
            crash=True,
        )


def run_route_audit(extra_routes: Optional[List[str]] = None) -> Dict[str, Any]:
    targets = list(ROUTE_AUDIT_TARGETS)
    if extra_routes:
        for r in extra_routes:
            targets.append((r, "extra"))

    import_check = verify_app_imports()
    results: List[Dict[str, Any]] = []

    if import_check["status"] == "FAIL":
        for route, desc in targets:
            results.append(
                _route_result(route, None, verdict="FAIL", issue=import_check["issue"], fix="Fix app import")
            )
    else:
        client, _ = _get_test_client()
        for route, desc in targets:
            results.append(audit_single_route(client, route, desc))

    fails = [r for r in results if r["verdict"] == "FAIL"]
    warns = [r for r in results if r["verdict"] == "WARNING"]
    if fails:
        overall = "FAIL"
    elif warns:
        overall = "WARNING"
    else:
        overall = "PASS"

    return {
        "title": "ThesisIQ Route Audit",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "import_check": import_check,
        "overall_status": overall,
        "routes": results,
        "research_only": True,
    }


def run_server_check() -> Dict[str, Any]:
    import_check = verify_app_imports()
    audit = run_route_audit()

    static_ok = True
    static_issue = ""
    chart_path = ROOT / "src" / "output"
    if not chart_path.exists():
        static_ok = False
        static_issue = "src/output missing (charts may fallback gracefully)"

    key_routes = [r for r in audit["routes"] if r["route"] in ("/research", "/research/supervisor", "/research/ticker/QQQ")]
    key_pass = all(r["verdict"] == "PASS" for r in key_routes)

    if import_check["status"] == "FAIL" or audit["overall_status"] == "FAIL":
        overall = "FAIL"
    elif not key_pass or audit["overall_status"] == "WARNING":
        overall = "WARNING"
    else:
        overall = "PASS"

    return {
        "title": "ThesisIQ Server Check",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "overall_status": overall,
        "import_check": import_check,
        "route_audit": audit,
        "static_assets": {"ok": static_ok, "issue": static_issue},
        "key_routes_ok": key_pass,
        "research_only": True,
    }


def run_app_health() -> Dict[str, Any]:
    from src.app.env_check import run_env_check

    env = run_env_check()
    server = run_server_check()

    blockers: List[str] = []
    if env.get("overall_status") == "FAIL":
        blockers.append("environment check failed")
    if server.get("overall_status") == "FAIL":
        blockers.append("server check failed")

    if blockers:
        label = "NOT_READY"
    elif env.get("overall_status") == "WARNING" or server.get("overall_status") == "WARNING":
        label = "DEGRADED"
    else:
        label = "HEALTHY"

    return {
        "title": "ThesisIQ App Health",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "health_label": label,
        "env_check": {"overall_status": env.get("overall_status")},
        "server_check": {"overall_status": server.get("overall_status")},
        "deployment_blockers": blockers,
        "research_only": True,
    }


def run_launch_check(*, skip_supervisor: bool = False) -> Dict[str, Any]:
    """Lightweight pre-launch validation — no heavy scans or live data probes."""
    from src.app.env_check import run_env_check

    env = run_env_check()
    import_check = verify_app_imports()
    audit = run_route_audit()

    blockers: List[str] = []
    if env.get("overall_status") == "FAIL":
        blockers.append("Fix environment failures before launch")
    if import_check["status"] == "FAIL":
        blockers.append(import_check.get("issue") or "App import failed")
    route_fails = [r for r in audit["routes"] if r["verdict"] == "FAIL"]
    if route_fails:
        blockers.append(f"{len(route_fails)} route(s) failing")

    ready = not blockers
    return {
        "title": "ThesisIQ Launch Check",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "launch_ready": ready,
        "env_status": env.get("overall_status"),
        "import_status": import_check["status"],
        "route_audit_status": audit["overall_status"],
        "blockers": blockers,
        "urls": [
            "http://localhost:8000/research",
            "http://localhost:8000/research/supervisor",
            "http://localhost:8000/research/ticker/QQQ",
        ],
        "research_only": True,
        "heavy_scans_run": False,
    }


def format_route_audit_console(report: Dict[str, Any]) -> str:
    lines = [f"\n🛣️  ROUTE AUDIT — {report.get('overall_status')}", ""]
    for r in report.get("routes") or []:
        icon = {"PASS": "✅", "WARNING": "⚠️", "FAIL": "❌"}.get(r["verdict"], "·")
        fix = f" → {r['recommended_fix']}" if r.get("recommended_fix") else ""
        lines.append(
            f"  {icon} {r['route']} [{r.get('status_code')}] {r['verdict']}"
            + (f" — {r['issue']}" if r.get("issue") else "")
            + fix
        )
    return "\n".join(lines)


def format_server_check_console(report: Dict[str, Any]) -> str:
    lines = [
        f"\n🖥️  SERVER CHECK — {report.get('overall_status')}",
        f"  Import: {report.get('import_check', {}).get('status')}",
        f"  Key routes OK: {report.get('key_routes_ok')}",
    ]
    audit = report.get("route_audit") or {}
    lines.append(format_route_audit_console(audit))
    return "\n".join(lines)
