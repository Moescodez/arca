"""
JOURNAL1 — Research outcome journal data models.

Research records only — not trades, not broker execution.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional

ResearchType = Literal[
    "Top 5 Candidate",
    "Blocked Candidate",
    "Watchlist Only",
    "Company Research",
    "Earnings Study",
    "Manual Thesis",
    "AI Evaluation",
]

JournalStatus = Literal[
    "open",
    "target_hit",
    "invalidation_hit",
    "expired",
    "manually_closed",
    "review_needed",
]

OutcomeLabel = Literal[
    "Working",
    "Target Hit",
    "Invalidation Hit",
    "Outperformed Benchmark",
    "Underperformed Benchmark",
    "Mixed",
    "Data Missing",
]

RESEARCH_ONLY_DISCLAIMER = (
    "Research journal entry only — theoretical reference levels, not trade advice. "
    "No broker execution."
)

NO_TRADE_NOTE = "No automatic execution — manual research accountability only."


@dataclass
class ReviewDates:
    plus_1d: Optional[str] = None
    plus_5d: Optional[str] = None
    plus_10d: Optional[str] = None
    plus_30d: Optional[str] = None
    post_earnings: Optional[str] = None


@dataclass
class WindowOutcome:
    window_days: int
    due_at: Optional[str] = None
    checked_at: Optional[str] = None
    current_price: Optional[float] = None
    current_return_pct: Optional[float] = None
    spy_return_pct: Optional[float] = None
    qqq_return_pct: Optional[float] = None
    relative_return_vs_spy: Optional[float] = None
    relative_return_vs_qqq: Optional[float] = None


@dataclass
class OutcomeState:
    current_price: Optional[float] = None
    current_return_pct: Optional[float] = None
    spy_return_same_window_pct: Optional[float] = None
    qqq_return_same_window_pct: Optional[float] = None
    relative_return_vs_spy: Optional[float] = None
    relative_return_vs_qqq: Optional[float] = None
    target_hit: bool = False
    invalidation_hit: bool = False
    target_hit_date: Optional[str] = None
    invalidation_hit_date: Optional[str] = None
    max_favorable_move_pct: Optional[float] = None
    max_adverse_move_pct: Optional[float] = None
    outcome_label: str = "Data Missing"
    windows: List[WindowOutcome] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    updated_at: Optional[str] = None


@dataclass
class JournalEntry:
    journal_id: str
    created_at: str
    ticker: str
    research_type: str
    source_report: Optional[str] = None
    source_snapshot_path: Optional[str] = None
    entry_price_reference: Optional[float] = None
    target_price: Optional[float] = None
    conservative_target: Optional[float] = None
    optimistic_target: Optional[float] = None
    invalidation_price: Optional[float] = None
    estimated_rr: Optional[float] = None
    final_research_label: Optional[str] = None
    ai_label: Optional[str] = None
    strategy_label: Optional[str] = None
    hard_gate_status: Optional[Dict[str, Any]] = None
    blocked_reasons: List[str] = field(default_factory=list)
    evidence_summary: Optional[str] = None
    source_agreement_status: Optional[str] = None
    data_coverage_status: Optional[str] = None
    thesis_summary: Optional[str] = None
    manual_notes: Optional[str] = None
    status: str = "open"
    review_dates: Dict[str, Optional[str]] = field(default_factory=dict)
    no_trade_note: str = NO_TRADE_NOTE
    research_only_disclaimer: str = RESEARCH_ONLY_DISCLAIMER
    outcome: Optional[Dict[str, Any]] = None
    earnings_tied: bool = False
    next_earnings_date: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def entry_from_dict(data: Dict[str, Any]) -> JournalEntry:
    known = {f.name for f in JournalEntry.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    kwargs = {k: v for k, v in data.items() if k in known}
    return JournalEntry(**kwargs)
