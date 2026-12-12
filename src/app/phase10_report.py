"""Phase 10 — final report generator."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_phase10_report() -> Dict[str, Any]:
    from src.research.timeframes import SUPPORTED_TIMEFRAMES

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    md_path = REPORTS / f"phase10_multitimeframe_chart_intelligence_report_{ts}.md"
    json_path = REPORTS / f"phase10_multitimeframe_chart_intelligence_report_{ts}.json"

    payload: Dict[str, Any] = {
        "phase": 10,
        "title": "Multi-timeframe chart intelligence and pattern QA",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "timeframes_supported": list(SUPPORTED_TIMEFRAMES),
        "commands_added": [
            "chart-refresh",
            "chart-status",
            "chart-timeframes",
            "chart-export",
            "technicals-refresh",
            "technicals-status",
            "pattern-scan",
            "pattern-status",
            "pattern-report",
            "pattern-qa",
            "ai-chart-review",
            "ai-chart-loop",
            "phase10-report",
        ],
        "pattern_qa_status": "deterministic PASS/FAIL/PASS_WITH_WARNINGS",
        "ai_chart_review_status": "rules-only default; LLM optional when enabled",
        "ui_routes_updated": [
            "/research/ticker/{TICKER}?tab=technicals&tf=",
            "/research/ticker/{TICKER}?tab=patterns&tf=",
        ],
        "known_limitations": [
            "Intraday data depends on provider limits",
            "LLM mode optional and disabled by default",
            "Pattern detection conservative by design",
            "Candidate patterns require manual review",
            "No broker execution",
            "No financial advice",
        ],
        "research_only": True,
    }

    md = f"""# Phase 10 — Multi-Timeframe Chart Intelligence Report

Generated: {payload['generated_at']}

## Timeframes supported
{', '.join(SUPPORTED_TIMEFRAMES)}

## Commands added
{chr(10).join('- ' + c for c in payload['commands_added'])}

## Pattern QA
Deterministic checks: bars, pivots, geometry, confidence caps, dedupe spam.

## AI chart review
Rules-only by default. LLM may summarize validated outputs only.

## UI
Technicals and patterns tabs support `tf` query param.

## Known limitations
{chr(10).join('- ' + x for x in payload['known_limitations'])}
"""
    md_path.write_text(md, encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    payload["report_md"] = str(md_path)
    payload["report_json"] = str(json_path)
    return payload
