"""STABILIZE-PR1 — app readiness report (dashboard + supervisor + ship mode)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def run_app_readiness_report() -> Dict[str, Any]:
    from src.app.about import build_about_payload
    from src.app.dashboard_audit import run_dashboard_audit
    from src.supervisor.ship_mode import run_ship_mode_status
    from src.supervisor.supervisor_state import run_supervisor_status

    supervisor = run_supervisor_status(persist=False)
    ship = run_ship_mode_status(run_tests=False)
    audit = run_dashboard_audit()

    payload = {
        "title": "ThesisIQ App Readiness Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "product": build_about_payload(),
        "supervisor_status": {
            "usable_today": supervisor.get("system_usable_today"),
            "readiness_label": (supervisor.get("dashboard_readiness") or {}).get("label"),
            "next_action": supervisor.get("next_recommended_action"),
        },
        "ship_mode": {
            "label": ship.get("ship_label"),
            "dashboard_usable": ship.get("dashboard_usable"),
            "pr_blockers": ship.get("pr_blockers"),
        },
        "dashboard_audit": {
            "pipeline_status": audit.get("pipeline_status"),
            "routes_ok": audit.get("routes_ok"),
            "issues": (audit.get("issues") or [])[:10],
        },
        "pr_ready_for_review": _pr_ready(supervisor, ship, audit),
        "research_only": True,
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _pr_ready(supervisor: Dict[str, Any], ship: Dict[str, Any], audit: Dict[str, Any]) -> bool:
    if not supervisor.get("system_usable_today"):
        return False
    if ship.get("ship_label") == "Keep Building":
        return False
    if audit.get("pipeline_status") not in ("PASS", "WARNING", None):
        return False
    if ship.get("pr_blockers"):
        return ship.get("ship_label") in ("PR Ready", "Demo Ready", "Portfolio Ready")
    return ship.get("ship_label") in ("PR Ready", "Demo Ready", "Portfolio Ready", "Stabilize Now")


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"app_readiness_report_{ts}.json"
    md_path = REPORTS / f"app_readiness_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = (
        f"# {payload['title']}\n\n"
        f"**Generated:** {payload['generated_at']}\n\n"
        f"**PR ready for review:** {payload.get('pr_ready_for_review')}\n\n"
        f"**Ship mode:** {(payload.get('ship_mode') or {}).get('label')}\n\n"
        f"**Dashboard audit:** {(payload.get('dashboard_audit') or {}).get('pipeline_status')}\n"
    )
    md_path.write_text(md, encoding="utf-8")
    latest = REPORTS / "app_readiness_report_latest.json"
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_app_readiness_console(payload: Dict[str, Any]) -> str:
    ship = payload.get("ship_mode") or {}
    audit = payload.get("dashboard_audit") or {}
    sup = payload.get("supervisor_status") or {}
    lines = [
        "",
        f"📋 {payload.get('title')}",
        f"   PR ready for review: {'yes' if payload.get('pr_ready_for_review') else 'no'}",
        f"   Ship mode: {ship.get('label')}",
        f"   Dashboard usable: {ship.get('dashboard_usable')}",
        f"   Dashboard audit: {audit.get('pipeline_status')}",
        f"   Supervisor usable today: {'yes' if sup.get('usable_today') else 'no'}",
    ]
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"   📄 {paths['markdown']}")
    return "\n".join(lines)
