"""ThesisIQ local research assistant — rules-first retrieval over artifacts."""

from src.assistant.answer_engine import ask, sources_for_ticker
from src.assistant.assistant_schemas import AssistantAnswer, SourceChunk
from src.assistant.citations import format_answer_console, format_evidence_list
from src.assistant.local_index import index_status, index_ticker, index_watchlist

__all__ = [
    "ask",
    "sources_for_ticker",
    "AssistantAnswer",
    "SourceChunk",
    "format_answer_console",
    "format_evidence_list",
    "index_status",
    "index_ticker",
    "index_watchlist",
]
