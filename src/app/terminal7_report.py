"""TERMINAL-7 — product polish final report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_terminal7_report() -> Dict[str, Any]:
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check
    from src.app.terminal7_product_audit import run_product_audit

    audit = run_product_audit()
    screenshot = run_screenshot_readiness_check()

    payload: Dict[str, Any] = {
        "title": "TERMINAL-7 Product Polish Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phase": "TERMINAL-7",
        "pages_audited": audit.get("routes_audited"),
        "ui_improvements": [
            "Dark command-center theme on /research",
            "Summary cards + primary research table + action panel",
            "Supervisor summary on dashboard",
            "Ticker header status cards and tab purpose labels",
            "Unified empty states with refresh commands and impact notes",
        ],
        "ticker_improvements": [
            "13-tab navigation with purpose headers",
            "Overview storytelling (what/why/blocked/next)",
            "Source freshness and quality badges per tab",
        ],
        "empty_states_improved": [
            "company", "technicals", "patterns", "strategy", "risk_plan",
            "options_research", "confluence", "news_catalysts", "earnings_intel",
            "analysts", "ai_thesis", "journal",
        ],
        "screenshot_readiness": screenshot.get("readiness_label"),
        "screenshot_blockers": screenshot.get("blockers"),
        "screenshot_warnings": screenshot.get("warnings"),
        "research_only": True,
        "known_limitations": [
            "Some tabs show empty states until CLI data refresh is run",
            "Live price may be missing without Yahoo cache",
            "Deployment warnings may appear until Docker/auth configured",
        ],
        "screenshot_ready": screenshot.get("readiness_label") in ("READY_FOR_SCREENSHOTS", "READY_WITH_WARNINGS"),
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal7_product_polish_report_{ts}.json"
    md_path = REPORTS / f"terminal7_product_polish_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    md = f"""# {payload['title']}

**Generated:** {payload['generated_at']}

## Screenshot readiness

**Label:** {payload['screenshot_readiness']}
**Screenshot-ready:** {payload['screenshot_ready']}

## Pages audited

{chr(10).join('- ' + r for r in (payload['pages_audited'] or []))}

## UI improvements

{chr(10).join('- ' + x for x in payload['ui_improvements'])}

## Ticker page improvements

{chr(10).join('- ' + x for x in payload['ticker_improvements'])}

## Known limitations

{chr(10).join('- ' + x for x in payload['known_limitations'])}
"""
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
