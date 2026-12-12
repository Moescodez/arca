"""Legacy SOXL setup scorer (archived — prefer ``src.scoring.rules_grader``)."""

from src.utils.legacy_shim import load_legacy_module

_mod = load_legacy_module("processors/setup_scorer.py")
SOXLSetupScorer = _mod.SOXLSetupScorer
SetupScore = _mod.SetupScore

__all__ = ["SOXLSetupScorer", "SetupScore"]
