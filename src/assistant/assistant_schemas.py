"""Phase 9 — local research assistant schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SourceChunk:
    ticker: Optional[str]
    artifact_path: str
    section: str
    field_path: str
    summary: str
    freshness: str = "unknown"
    confidence: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "artifact_path": self.artifact_path,
            "section": self.section,
            "field_path": self.field_path,
            "summary": self.summary,
            "freshness": self.freshness,
            "confidence": self.confidence,
        }


@dataclass
class AssistantAnswer:
    question: str
    direct_answer: str
    evidence: List[SourceChunk] = field(default_factory=list)
    missing_data: List[str] = field(default_factory=list)
    stale_data: List[str] = field(default_factory=list)
    suggested_commands: List[str] = field(default_factory=list)
    mode: str = "rules_only"
    manual_review_required: bool = False
    views: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "question": self.question,
            "direct_answer": self.direct_answer,
            "evidence": [e.to_dict() for e in self.evidence],
            "missing_data": self.missing_data,
            "stale_data": self.stale_data,
            "suggested_commands": self.suggested_commands,
            "mode": self.mode,
            "manual_review_required": self.manual_review_required,
            "views": self.views,
            "research_only": True,
        }
