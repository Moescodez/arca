"""STABILIZE-PR1 — final stabilization build report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

REPORTS = Path(__file__).resolve().parents[2] / "reports"


def write_stabilize_pr1_report(
    *,
    branding_changes: list,
    test_results: Optional[Dict[str, Any]] = None,
    ship_mode: Optional[Dict[str, Any]] = None,
    dashboard_audit: Optional[Dict[str, Any]] = None,
    app_readiness: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "title": "STABILIZE-PR1 Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branding_references_replaced": branding_changes,
        "tests": test_results or {},
        "dashboard_status": dashboard_audit or {},
        "ship_mode_status": ship_mode or {},
        "app_readiness": app_readiness or {},
        "known_limitations": [
            "Top 5 may remain empty under strict evidence gates",
            "Legacy report filename prefixes retained for compatibility",
            "Internal module names still reference SOXL where historical",
            "Polygon/Massive rate limits may force Yahoo fallback",
        ],
        "pr_ready_for_review": bool((app_readiness or {}).get("pr_ready_for_review")),
        "research_only": True,
    }
    json_path = REPORTS / f"stabilize_pr1_report_{ts}.json"
    md_path = REPORTS / f"stabilize_pr1_report_{ts}.md"
    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_lines = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**PR ready for review:** {payload['pr_ready_for_review']}",
        "",
        "## Branding updates",
        "",
    ]
    for item in branding_changes:
        md_lines.append(f"- {item}")
    md_lines.extend(
        [
            "",
            "## Ship mode",
            "",
            str((ship_mode or {}).get("ship_label", "—")),
            "",
            "## Dashboard audit",
            "",
            str((dashboard_audit or {}).get("pipeline_status", "—")),
            "",
            "## Known limitations",
            "",
        ]
    )
    for lim in payload["known_limitations"]:
        md_lines.append(f"- {lim}")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
