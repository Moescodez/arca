"""
Phase V3G — V3 intelligence report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]

V3_MODULES = [
    "V3A — Universe comparison",
    "V3B — Ticker deep dive",
    "V3C — PLTR driver context",
    "V3D — What changed",
    "V3E — Notion workflow polish",
    "V3F — Dashboard-ready data",
    "V3G — V3 report",
]


def build_v3_report_payload() -> Dict[str, Any]:
    from src.app.change_detection import detect_changes
    from src.app.dashboard_data import build_dashboard_payload
    from src.integrations.notion_sync_status import build_notion_status

    changes = detect_changes()
    dashboard = build_dashboard_payload()
    notion = build_notion_status()

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "v3_modules": V3_MODULES,
        "what_changed_summary": {
            "total": changes.get("total_changes"),
            "improved": changes.get("improved_tickers"),
            "worsened": changes.get("worsened_tickers"),
            "message": changes.get("message"),
        },
        "notion_status": notion,
        "dashboard_data_path": str(ROOT / "reports" / "dashboard_latest.json"),
        "dashboard_summary": dashboard.get("latest_watchlist"),
        "next_recommended_phase": "V4 calibration and learning loop",
    }


def format_v3_report_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# V3 Intelligence Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        "",
        "## V3 Modules",
        "",
    ]
    for m in payload.get("v3_modules") or []:
        lines.append(f"- {m}")
    wc = payload.get("what_changed_summary") or {}
    lines.extend(
        [
            "",
            "## What Changed",
            "",
            f"Total changes: {wc.get('total', 'n/a')}",
            f"Improved: {', '.join(wc.get('improved') or []) or 'none'}",
            f"Worsened: {', '.join(wc.get('worsened') or []) or 'none'}",
            "",
            "## Notion Status",
            "",
            f"Database: {payload.get('notion_status', {}).get('database_id_masked')}",
            "",
            "## Dashboard Data",
            "",
            f"Path: {payload.get('dashboard_data_path')}",
            "",
            f"**Next:** {payload.get('next_recommended_phase')}",
        ]
    )
    return "\n".join(lines)


def write_v3_intelligence_report() -> Dict[str, str]:
    payload = build_v3_report_payload()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = reports / f"v3_intelligence_report_{ts}.md"
    js = reports / f"v3_intelligence_report_{ts}.json"
    md.write_text(format_v3_report_markdown(payload), encoding="utf-8")
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"markdown_path": str(md), "json_path": str(js)}
