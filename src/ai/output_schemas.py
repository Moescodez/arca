"""TERMINAL-8 — Structured AI output schemas."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


CONFIDENCE_LABELS = (
    "HIGH_CONFIDENCE_SOURCE_GROUNDED",
    "MODERATE_CONFIDENCE_SOURCE_GROUNDED",
    "LOW_CONFIDENCE_MISSING_DATA",
    "INSUFFICIENT_EVIDENCE",
    "RULES_ONLY",
)

MODES = ("rules_only", "llm", "hybrid")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class SourceReference:
    section: str
    source: str
    source_type: str = "internal_artifact"
    artifact_path: str = ""
    freshness: str = ""


@dataclass
class AIBaseOutput:
    summary: str = ""
    bullish_case: str = ""
    bearish_case: str = ""
    neutral_case: str = ""
    key_evidence: List[str] = field(default_factory=list)
    missing_evidence: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    source_references: List[Dict[str, Any]] = field(default_factory=list)
    confidence_label: str = "INSUFFICIENT_EVIDENCE"
    manual_review_required: bool = True
    evidence_gate_status: str = ""
    forbidden_language_check: str = "not_run"
    generated_at: str = field(default_factory=_now_iso)
    model_used: str = "rules-only"
    mode: str = "rules_only"
    guardrail_status: str = "pending"
    guardrail_warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AIResearchBrief(AIBaseOutput):
    ticker: str = ""
    research_label: str = ""
    technical_interpretation: str = ""
    options_interpretation: str = ""
    news_interpretation: str = ""
    earnings_analyst_interpretation: str = ""
    confluence_explanation: str = ""
    manual_review_checklist: List[str] = field(default_factory=list)
    evidence_packet_freshness: str = ""
    provider_status: str = ""


@dataclass
class TickerThesisReview(AIBaseOutput):
    ticker: str = ""
    ai_research_brief: str = ""
    evidence_used: List[str] = field(default_factory=list)
    technical_interpretation: str = ""
    options_interpretation: str = ""
    news_catalyst_interpretation: str = ""
    earnings_analyst_interpretation: str = ""
    confluence_explanation: str = ""
    manual_review_checklist: List[str] = field(default_factory=list)


@dataclass
class EvidenceConflictReview(AIBaseOutput):
    ticker: str = ""
    conflict_details: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class NewsDigestReview(AIBaseOutput):
    ticker: str = ""
    cluster_summaries: List[Dict[str, Any]] = field(default_factory=list)
    source_conflicts: List[str] = field(default_factory=list)
    thesis_impact: str = ""
    metadata_only: bool = False


@dataclass
class OptionsResearchReview(AIBaseOutput):
    ticker: str = ""
    liquidity_summary: str = ""
    dte_fit: str = ""
    spread_risk: str = ""
    earnings_risk: str = ""
    best_candidates: List[Dict[str, Any]] = field(default_factory=list)
    rejected_contracts: List[Dict[str, Any]] = field(default_factory=list)
    manual_review_checklist: List[str] = field(default_factory=list)


@dataclass
class ConfluenceExplanation(AIBaseOutput):
    ticker: str = ""
    confluence_score: str = ""
    why_high_or_low: str = ""
    what_agrees: List[str] = field(default_factory=list)
    what_blocks_promotion: List[str] = field(default_factory=list)
    would_improve_confidence: List[str] = field(default_factory=list)


@dataclass
class SupervisorAIReview(AIBaseOutput):
    llm_enabled: bool = False
    provider_health: str = ""
    stale_outputs: List[str] = field(default_factory=list)
    tickers_needing_refresh: List[str] = field(default_factory=list)
    guardrail_failures: List[str] = field(default_factory=list)
    cost_warnings: List[str] = field(default_factory=list)
    missing_evidence_packets: List[str] = field(default_factory=list)
    next_actions: List[str] = field(default_factory=list)


def validate_output_dict(data: Dict[str, Any], *, schema: str = "AIResearchBrief") -> Dict[str, Any]:
    """Light validation — ensure required keys exist with safe defaults."""
    base = AIResearchBrief().to_dict() if schema == "AIResearchBrief" else AIBaseOutput().to_dict()
    out = {**base, **{k: v for k, v in data.items() if k in base or k.startswith("_") is False}}
    if out.get("confidence_label") not in CONFIDENCE_LABELS:
        out["confidence_label"] = "LOW_CONFIDENCE_MISSING_DATA"
    if out.get("mode") not in MODES:
        out["mode"] = "rules_only"
    return out
