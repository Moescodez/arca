"""TERMINAL-8 — Source-grounded AI research intelligence layer."""

from src.ai.evidence_compiler import compile_evidence_packet, save_evidence_packet
from src.ai.pipeline import (
    run_ai_batch_review,
    run_ai_confluence_explain,
    run_ai_freshness_check,
    run_ai_news_brief,
    run_ai_options_review,
    run_ai_research_brief,
    run_ai_thesis_refresh,
)
from src.ai.provider_registry import get_provider_status
from src.ai.llm_health import run_provider_health

__all__ = [
    "compile_evidence_packet",
    "save_evidence_packet",
    "run_ai_research_brief",
    "run_ai_thesis_refresh",
    "run_ai_freshness_check",
    "run_ai_news_brief",
    "run_ai_options_review",
    "run_ai_confluence_explain",
    "run_ai_batch_review",
    "get_provider_status",
    "run_provider_health",
]
