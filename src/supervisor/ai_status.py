"""TERMINAL-8 — Supervisor AI status and review."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]


def run_supervisor_ai_status() -> Dict[str, Any]:
    from src.ai.llm_cost_control import cost_report
    from src.ai.llm_health import run_provider_health
    from src.ai.provider_registry import is_llm_enabled
    from src.research.ticker_data import COMPANIES_ROOT, load_artifact

    health = run_provider_health()
    cost = cost_report()
    stale = []
    missing_packets = []
    guardrail_failures = []

    if COMPANIES_ROOT.exists():
        for d in sorted(COMPANIES_ROOT.iterdir())[:30]:
            if not d.is_dir():
                continue
            sym = d.name
            pkt = load_artifact(sym, "ai_evidence_packet.json")
            if not pkt:
                missing_packets.append(sym)
            brief = load_artifact(sym, "ai_research_brief.json")
            if brief and brief.get("guardrail_status") == "NEEDS_REVIEW":
                guardrail_failures.append(sym)
            if pkt and brief:
                if pkt.get("generated_at", "") > brief.get("generated_at", ""):
                    stale.append(sym)

    return {
        "llm_enabled": is_llm_enabled(),
        "provider_health": health.get("health_label"),
        "rules_only_fallback": True,
        "stale_ai_outputs": stale[:10],
        "tickers_needing_ai_refresh": stale[:10],
        "guardrail_failures": guardrail_failures[:10],
        "missing_evidence_packets": missing_packets[:10],
        "cost_warnings": [] if not cost.get("estimated_usd") else [f"Estimated spend today: ${cost['estimated_usd']}"],
        "next_actions": [
            "python main.py ai-evidence-packet --ticker AMD --save",
            "python main.py ai-research-brief --ticker AMD --mode rules-only",
            "python main.py supervisor-ai-review --latest",
        ],
        "research_only": True,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def format_supervisor_ai_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"\n🤖 SUPERVISOR AI STATUS",
        f"  LLM enabled: {payload.get('llm_enabled')}",
        f"  Provider health: {payload.get('provider_health')}",
        f"  Rules-only fallback: {payload.get('rules_only_fallback')}",
    ]
    if payload.get("missing_evidence_packets"):
        lines.append(f"  Missing packets: {', '.join(payload['missing_evidence_packets'][:5])}")
    if payload.get("guardrail_failures"):
        lines.append(f"  Guardrail failures: {', '.join(payload['guardrail_failures'][:5])}")
    for a in payload.get("next_actions") or []:
        lines.append(f"  → {a}")
    return "\n".join(lines)


def run_supervisor_ai_review(*, latest: bool = True) -> Dict[str, Any]:
    from src.ai.output_schemas import SupervisorAIReview

    status = run_supervisor_ai_status()
    review = SupervisorAIReview(
        summary="Supervisor AI layer review — no auto LLM runs.",
        llm_enabled=status.get("llm_enabled", False),
        provider_health=str(status.get("provider_health")),
        stale_outputs=status.get("stale_ai_outputs") or [],
        tickers_needing_refresh=status.get("tickers_needing_ai_refresh") or [],
        guardrail_failures=status.get("guardrail_failures") or [],
        cost_warnings=status.get("cost_warnings") or [],
        missing_evidence_packets=status.get("missing_evidence_packets") or [],
        next_actions=status.get("next_actions") or [],
        mode="rules_only",
        confidence_label="RULES_ONLY",
        manual_review_required=True,
    ).to_dict()
    review["latest"] = latest
    return review
