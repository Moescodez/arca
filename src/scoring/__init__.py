"""
Scoring layer for SOXL Ultimate.

Phase 1: legacy weighted indicator scorer (``LegacySetupScorer``).
Phase 2: rules-based grader (``RulesGrader``) aligned with ``strategy/rules.md``.

See ``strategy/rules.md`` for the target grading model.
"""

from src.processors.setup_scorer import SOXLSetupScorer as LegacySetupScorer, SetupScore
from src.scoring.rules_grader import RulesGrader, RulesGradeResult, get_rules_grader

__all__ = [
    "LegacySetupScorer",
    "SetupScore",
    "RulesGrader",
    "RulesGradeResult",
    "get_legacy_scorer",
    "get_rules_grader",
    "SOXLSetupScorer",
]


def get_legacy_scorer() -> LegacySetupScorer:
    """Return the Phase 1 legacy scorer (kept for backtest comparison)."""
    return LegacySetupScorer()


# Backward-compatible alias used across the codebase today
SOXLSetupScorer = LegacySetupScorer
