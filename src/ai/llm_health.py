"""TERMINAL-8 — LLM provider health checks."""

from __future__ import annotations

from typing import Any, Dict

from src.ai.provider_registry import get_provider_status, is_llm_enabled


def run_provider_health() -> Dict[str, Any]:
    status = get_provider_status()
    health = "HEALTHY" if status["llm_enabled"] else "RULES_ONLY_OK"
    blockers = []
    if not status["llm_enabled"]:
        if status["status"] == "PROVIDER_AUTH_FAILED":
            health = "AUTH_FAILED"
            blockers.append("API key missing or placeholder — set OPENAI_API_KEY and THESIQ_LLM_ENABLED=true")
        else:
            blockers.append("LLM disabled — rules-only mode active (safe default)")
    return {
        **status,
        "health_label": health,
        "blockers": blockers,
        "research_only": True,
    }
