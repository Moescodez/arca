"""TERMINAL-7 — product quality audit report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

AUDIT_ROUTES = [
    "/research",
    "/research/supervisor",
    "/research/ticker/AMD",
    "/research/ticker/PLTR",
]

FINDINGS = [
    {"area": "dashboard", "issue": "Light theme + mascot felt non-professional", "fix": "Dark command-center theme"},
    {"area": "dashboard", "issue": "Too many panels without clear hierarchy", "fix": "Summary cards + action panel first"},
    {"area": "dashboard", "issue": "Research table columns not aligned to workflow", "fix": "Confluence/risk/options columns"},
    {"area": "ticker", "issue": "Tabs lack purpose labels", "fix": "Tab purpose + freshness badges"},
    {"area": "ticker", "issue": "Overview did not tell research story", "fix": "So-what cards + next action"},
    {"area": "empty_states", "issue": "Inconsistent missing-data UX", "fix": "Unified empty states with impact notes"},
]


def run_product_audit() -> Dict[str, Any]:
    route_results: List[Dict[str, Any]] = []
    try:
        from fastapi.testclient import TestClient
        from src.webhook_server import app

        client = TestClient(app)
        for route in AUDIT_ROUTES:
            resp = client.get(route)
            text = resp.text or ""
            route_results.append(
                {
                    "route": route,
                    "status_code": resp.status_code,
                    "ok": resp.status_code == 200,
                    "has_traceback": "Traceback" in text,
                    "size_kb": round(len(text) / 1024, 1),
                }
            )
    except Exception as exc:
        route_results.append({"route": "all", "error": str(exc)[:200]})

    payload = {
        "title": "TERMINAL-7 Product Quality Audit",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "routes_audited": AUDIT_ROUTES,
        "route_results": route_results,
        "findings": FINDINGS,
        "research_only": True,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal7_product_audit_{ts}.json"
    md_path = REPORTS / f"terminal7_product_audit_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = (
        f"# {payload['title']}\n\n"
        f"**Generated:** {payload['generated_at']}\n\n"
        "## Routes\n\n"
        + "\n".join(f"- `{r['route']}` — HTTP {r.get('status_code')}" for r in route_results)
        + "\n\n## Findings\n\n"
        + "\n".join(f"- **{f['area']}**: {f['issue']} → {f['fix']}" for f in FINDINGS)
        + "\n"
    )
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
