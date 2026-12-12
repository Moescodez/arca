"""Phase 9 final report."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_phase9_report() -> dict:
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    screenshot = run_screenshot_readiness_check()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "title": "Phase 9 — Local Research Assistant",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "board_sync": {
            "module": "src/research/board_sync.py",
            "commands": ["board-record", "board-sync", "board-health"],
            "behavior": "Synthesizes board-compatible records from local artifacts when export missing",
        },
        "assistant": {
            "module": "src/assistant/",
            "commands": ["thesis-assistant ask", "thesis-assistant index-status", "thesis-assistant sources"],
            "mode_default": "rules_only",
            "ui_route": "/research/assistant",
        },
        "daily_report": {"command": "daily-report", "module": "src/app/daily_report.py"},
        "watchlist": {"command": "watchlist", "module": "src/app/watchlist_manager.py"},
        "docs_updated": [
            "PROJECT_STATUS.md",
            "README.md",
            "docs/COMMANDS.md",
            "docs/ARCHITECTURE.md",
        ],
        "screenshot_readiness": screenshot.get("readiness_label"),
        "known_limitations": [
            "Assistant uses deterministic retrieval — not semantic search",
            "LLM mode optional and disabled by default",
            "Quality depends on refreshed local artifacts",
            "No broker execution",
        ],
        "recommended_next_step": "Run full-cycle-run on watchlist tickers then board-sync --repair",
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    md_path = REPORTS / f"phase9_local_research_assistant_report_{stamp}.md"
    json_path = REPORTS / f"phase9_local_research_assistant_report_{stamp}.json"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md = f"""# Phase 9 — Local Research Assistant Report

Generated: {payload['generated_at']}

## Board sync
- Module: `{payload['board_sync']['module']}`
- Commands: {', '.join(payload['board_sync']['commands'])}

## Assistant
- Route: `{payload['assistant']['ui_route']}`
- Default mode: {payload['assistant']['mode_default']}

## Screenshot readiness
{payload['screenshot_readiness']}

## Limitations
{chr(10).join('- ' + x for x in payload['known_limitations'])}
"""
    md_path.write_text(md, encoding="utf-8")
    payload["markdown"] = str(md_path)
    payload["json"] = str(json_path)
    return payload
