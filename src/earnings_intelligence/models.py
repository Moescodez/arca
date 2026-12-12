"""Earnings Intelligence domain models — Quartr-shaped canonical document."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class EarningsDocument:
    """Full Quartr-equivalent earnings research document."""

    ticker: str
    quarter: Optional[str] = None
    earnings_date: Optional[str] = None
    revenue_comment: str = ""
    margin_comment: str = ""
    guidance_comment: str = ""
    management_tone: str = ""
    management_tone_label: str = "Unknown"
    earnings_quality_label: str = "Unknown"
    key_risks: str = ""
    key_opportunities: str = ""
    analyst_questions_summary: str = ""
    bullish_points: str = ""
    bearish_points: str = ""
    transcript_confidence: str = "none"
    research_summary: str = ""
    source: str = "earnings_intelligence"
    sources_used: List[str] = field(default_factory=list)
    confidence: str = "low"
    available: bool = False
    is_manual_override: bool = False
    field_provenance: Dict[str, str] = field(default_factory=dict)
    primary_news_headline: Optional[str] = None
    fetched_at: Optional[str] = None

    def to_quartr_note(self) -> Dict[str, Any]:
        """Map to legacy Quartr note / scan record field names."""
        return {
            "ticker": self.ticker,
            "quarter": self.quarter,
            "earnings_date": self.earnings_date,
            "revenue_comment": self.revenue_comment,
            "margin_comment": self.margin_comment,
            "guidance_comment": self.guidance_comment,
            "management_tone": self.management_tone,
            "management_tone_label": self.management_tone_label,
            "earnings_quality_label": self.earnings_quality_label,
            "key_risks": self.key_risks,
            "key_opportunities": self.key_opportunities,
            "analyst_questions_summary": self.analyst_questions_summary,
            "bullish_points": self.bullish_points,
            "bearish_points": self.bearish_points,
            "transcript_confidence": self.transcript_confidence,
            "quartr_research_summary": self.research_summary,
            "source": self.source,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
