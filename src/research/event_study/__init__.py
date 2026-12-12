"""Conditional event-study engine (owner approved design 2026-11-18: docs/research/capability_audit/EVENT_STUDY_ENGINE_DESIGN.md).

Measures, separately and never merged:
  Q1 event rate; Q2 conditional outcome probabilities; Q3 conditional outcome distributions; Q4 differences against
  baselines with uncertainty; Q5 net trading expectancy, only from a trade rule run through a verified execution engine.

Read-only research tool: no registry writes, no network, no trials, no protected dates. Reuses verified functions
(stage234 wilson / cluster_difference / apply_holm, evidence_gate.holm, protected.assert_permitted).
"""
from src.research.event_study.engine import run  # noqa: F401
from src.research.event_study.spec import freeze  # noqa: F401
