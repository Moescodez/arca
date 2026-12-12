"""Backward-compatible re-exports for QQQ orchestrator."""

from src.research.ticker_orchestrator import (  # noqa: F401
    run_qqq_research,
    run_ticker_research,
)

__all__ = ["run_qqq_research", "run_ticker_research"]
