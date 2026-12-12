"""TERMINAL-8 — AI research intelligence final report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_terminal8_report() -> Dict[str, Any]:
    from src.ai.llm_health import run_provider_health
    from src.ai.provider_registry import is_llm_enabled
    from src.app.screenshot_readiness_check import run_screenshot_readiness_check

    health = run_provider_health()
    screenshot = run_screenshot_readiness_check()

    payload: Dict[str, Any] = {
        "title": "TERMINAL-8 AI Research Intelligence Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "phase": "TERMINAL-8",
        "architecture": [
            "src/ai/ provider registry, model router, evidence compiler",
            "Structured output schemas + prompt registry + guardrails",
            "LLM cache + cost control + supervisor AI status",
        ],
        "model_routing_status": health.get("status"),
        "llm_configured": is_llm_enabled(),
        "rules_only_ready": True,
        "evidence_packet_command": "python main.py ai-evidence-packet --ticker TICKER --save",
        "guardrail_status": "active",
        "ai_commands_added": [
            "ai-status", "ai-provider-health", "ai-evidence-packet", "ai-research-brief",
            "ai-thesis-refresh", "ai-freshness-check", "ai-verify-output", "ai-guardrail-check",
            "ai-batch-review", "ai-cost-report", "ai-cache-clear", "ai-cache-status",
            "ai-news-brief", "ai-options-review", "ai-confluence-explain",
            "supervisor-ai-status", "supervisor-ai-review",
        ],
        "ui_changes": ["AI Thesis tab — 13 sections with guardrail/mode/freshness"],
        "docs_updated": [
            "docs/AI_RESEARCH_LAYER.md",
            "docs/LLM_GUARDRAILS.md",
            "docs/AI_PROVIDER_SETUP.md",
            "docs/SAFETY_GUARDRAILS.md",
        ],
        "screenshot_readiness": screenshot.get("readiness_label"),
        "known_limitations": [
            "AI currentness depends on refreshed data pipelines",
            "LLM mode requires THESIQ_LLM_ENABLED and OPENAI_API_KEY",
            "Rules-only mode is safer but less fluent",
            "AI cannot summarize unavailable full articles",
            "AI cannot override evidence gates",
        ],
        "next_recommended_step": "Run ai-evidence-packet + ai-thesis-refresh for demo tickers before screenshots",
        "research_only": True,
    }

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"terminal8_ai_research_intelligence_report_{ts}.json"
    md_path = REPORTS / f"terminal8_ai_research_intelligence_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md = f"""# {payload['title']}

**Generated:** {payload['generated_at']}

## Status

- LLM configured: {payload['llm_configured']}
- Rules-only ready: {payload['rules_only_ready']}
- Model routing: {payload['model_routing_status']}
- Screenshot readiness: {payload['screenshot_readiness']}

## Commands

{chr(10).join('- `python main.py ' + c + '`' for c in payload['ai_commands_added'])}
"""
    md_path.write_text(md, encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    return payload
