"""Phase 16 — Multi-universe opportunity ranking and category grouping."""

from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.options_scoring import enrich_opportunity_scores, format_options_console_line
from src.opportunity.scoring import compute_opportunity_score, rank_opportunities
from src.opportunity.tiers import (
    build_opportunity_tiers,
    classify_opportunity_tier,
    is_trade_ready,
)

__all__ = [
    "enrich_opportunity_metadata",
    "build_grouped_opportunities",
    "format_grouped_console",
    "compute_opportunity_score",
    "rank_opportunities",
    "build_opportunity_tiers",
    "classify_opportunity_tier",
    "is_trade_ready",
    "enrich_opportunity_scores",
    "format_options_console_line",
]
