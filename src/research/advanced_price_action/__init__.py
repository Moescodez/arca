"""Causal, evidence-first price-action research components."""

from .event_schema import OutcomeLabel, ResearchEvent
from .stage1_spec import build_stage1_spec

__all__ = ["OutcomeLabel", "ResearchEvent", "build_stage1_spec"]
