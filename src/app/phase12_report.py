"""Phase 12 — operator workflow glue final report."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_phase12_report() -> dict:
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check
    from src.research.freshness import workspace_freshness, resolve_freshness_tickers

    screenshot = run_screenshot_readiness_check()
    tickers = resolve_freshness_tickers(watchlist=True)
    fresh = workspace_freshness(tickers[:8])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "title": "Phase 12 — Operator Workflow Glue",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "populate_workspace": {
            "module": "src/app/populate_workspace.py",
            "command": "populate-workspace",
            "statuses": ["POPULATE_READY", "POPULATE_READY_WITH_WARNINGS", "POPULATE_FAILED"],
        },
        "freshness": {
            "module": "src/research/freshness.py",
            "command": "freshness",
            "desk_statuses": ["FRESH", "STALE", "MISSING", "UNKNOWN", "RATE_LIMITED"],
            "snapshot": fresh.get("desk_status_totals"),
        },
        "scenario_history": {
            "module": "src/research/scenario_history.py",
            "command": "scenario-history",
            "artifact": "data/research/companies/{TICKER}/scenario_history.jsonl",
        },
        "launcher": "Launchers/ThesisIQ Full Populate.command",
        "docs_updated": [
            "PROJECT_STATUS.md",
            "README.md",
            "docs/COMMANDS.md",
            "docs/OPERATOR_WORKFLOW.md",
        ],
        "screenshot_readiness": screenshot.get("readiness_label"),
        "known_limitations": [
            "Populate runs full-cycle-run — can take several minutes on large watchlists",
            "Freshness thresholds are artifact-age based — not live quote timestamps",
            "Scenario history appends on weekly expectancy compute only",
            "LLM disabled by default — rules-only AI thesis refresh",
        ],
        "recommended_next_step": "Double-click Launchers/ThesisIQ Full Populate.command before demo screenshots",
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    md_path = REPORTS / f"phase12_operator_workflow_glue_report_{stamp}.md"
    json_path = REPORTS / f"phase12_operator_workflow_glue_report_{stamp}.json"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    md = f"""# Phase 12 — Operator Workflow Glue Report

Generated: {payload['generated_at']}

## Populate workspace
- Command: `python main.py populate-workspace --watchlist --safe --fast`
- Module: `{payload['populate_workspace']['module']}`

## Freshness
- Command: `python main.py freshness --watchlist`
- Desk totals: {json.dumps(payload['freshness']['snapshot'])}

## Scenario history
- Command: `python main.py scenario-history --ticker AMD`
- Artifact: `{payload['scenario_history']['artifact']}`

## Mac launcher
- `{payload['launcher']}`

## Screenshot readiness
{payload['screenshot_readiness']}

## Limitations
{chr(10).join('- ' + x for x in payload['known_limitations'])}
"""
    md_path.write_text(md, encoding="utf-8")
    payload["markdown"] = str(md_path)
    payload["json"] = str(json_path)
    return payload
