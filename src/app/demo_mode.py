"""TERMINAL-5 — demo mode: lightweight prep for portfolio screenshots."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

SCREENSHOT_ROUTES = [
    "http://localhost:8000/research",
    "http://localhost:8000/research/supervisor",
    "http://localhost:8000/research/ticker/AMD?tab=overview",
    "http://localhost:8000/research/ticker/AMD?tab=technicals",
    "http://localhost:8000/research/ticker/AMD?tab=patterns",
    "http://localhost:8000/research/ticker/AMD?tab=options_research",
    "http://localhost:8000/research/ticker/AMD?tab=confluence",
    "http://localhost:8000/research/ticker/PLTR?tab=overview",
]


def _source_freshness() -> Dict[str, Any]:
    try:
        from src.app.research_dashboard import build_research_board_payload

        board = build_research_board_payload()
        health = board.get("source_health_snapshot") or board.get("datafill_panels") or {}
        return {"status": "OK", "snapshot": str(health)[:300]}
    except Exception as exc:
        return {"status": "WARNING", "issue": str(exc)[:200]}


def run_demo_mode(*, safe: bool = True) -> Dict[str, Any]:
    from src.app.env_check import run_env_check
    from src.app.server_check import run_launch_check, run_route_audit

    env = run_env_check()
    launch = run_launch_check()
    routes = run_route_audit()

    confluence_status = "skipped"
    confluence_detail = "safe mode — no universe scan"
    if not safe:
        try:
            from src.research.confluence_report import confluence_scan

            result = confluence_scan(universe="core_watchlist", safe=True, persist=False)
            confluence_status = "OK"
            confluence_detail = f"{len(result.get('rows') or [])} tickers evaluated"
        except Exception as exc:
            confluence_status = "WARNING"
            confluence_detail = str(exc)[:200]

    blockers: List[str] = []
    if launch.get("blockers"):
        blockers.extend(launch["blockers"])
    if routes.get("overall_status") == "FAIL":
        blockers.append("Route audit failed — fix before demo")

    if blockers:
        demo_label = "NOT_READY"
    elif routes.get("overall_status") == "WARNING":
        demo_label = "PARTIAL"
    else:
        demo_label = "READY"

    payload = {
        "title": "ThesisIQ Demo Mode Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "demo_label": demo_label,
        "safe_mode": safe,
        "env_status": env.get("overall_status"),
        "launch_ready": launch.get("launch_ready"),
        "route_audit_status": routes.get("overall_status"),
        "source_freshness": _source_freshness(),
        "confluence_status": confluence_status,
        "confluence_detail": confluence_detail,
        "screenshot_routes": SCREENSHOT_ROUTES,
        "blockers": blockers,
        "research_only": True,
        "disclaimer": "Research-only decision support — not financial advice, not trade execution.",
    }
    paths = _write_demo_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_demo_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"demo_mode_{ts}.json"
    md_path = REPORTS / f"demo_mode_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**Demo label:** {payload['demo_label']}",
        f"**Safe mode:** {payload['safe_mode']}",
        "",
        "## Status",
        "",
        f"- Env: {payload.get('env_status')}",
        f"- Launch ready: {payload.get('launch_ready')}",
        f"- Route audit: {payload.get('route_audit_status')}",
        f"- Confluence: {payload.get('confluence_status')} — {payload.get('confluence_detail')}",
        "",
        "## Screenshot routes",
        "",
    ]
    for r in payload.get("screenshot_routes") or []:
        lines.append(f"- {r}")
    if payload.get("blockers"):
        lines.extend(["", "## Blockers", ""])
        for b in payload["blockers"]:
            lines.append(f"- {b}")
    lines.extend(["", payload.get("disclaimer", ""), ""])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
