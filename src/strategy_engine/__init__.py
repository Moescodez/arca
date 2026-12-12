"""
Strategy rules, grading, and intraday sub-strategies (canonical path).

See ``strategy/rules.md`` for the official rules grader behavior.
"""

from src.scoring import (
    RulesGrader,
    RulesGradeResult,
    get_rules_grader,
    get_legacy_scorer,
    LegacySetupScorer,
    SetupScore,
)
from src.strategies.orb_fvg_strategy import ORBFVGStrategy, ORBSetup

__all__ = [
    "RulesGrader",
    "RulesGradeResult",
    "get_rules_grader",
    "get_legacy_scorer",
    "LegacySetupScorer",
    "SetupScore",
    "ORBFVGStrategy",
    "ORBSetup",
]
