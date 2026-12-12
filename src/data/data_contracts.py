"""
Normalized data contracts — all sources map into comparable structures.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class QuoteRecord:
    ticker: str
    price: Optional[float] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    timestamp: Optional[str] = None
    source: str = "unknown"
    source_latency: Optional[str] = None
    raw_source_id: Optional[str] = None
    confidence: str = "Low"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class OHLCVFrameMeta:
    ticker: str
    start: Optional[str] = None
    end: Optional[str] = None
    interval: str = "1d"
    rows: int = 0
    adjusted: bool = True
    source: str = "empty"
    cache_used: bool = False
    cache_age_days: Optional[int] = None
    missing_bars: bool = False
    confidence: str = "Insufficient"
    source_attempts: List[str] = field(default_factory=list)
    stale_cache_warning: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FundamentalsRecord:
    ticker: str
    revenue_growth: Optional[float] = None
    earnings_growth: Optional[float] = None
    gross_margin: Optional[float] = None
    operating_margin: Optional[float] = None
    free_cash_flow: Optional[float] = None
    debt: Optional[float] = None
    cash: Optional[float] = None
    market_cap: Optional[float] = None
    source: str = "unknown"
    fiscal_period: Optional[str] = None
    as_of_date: Optional[str] = None
    confidence: str = "Insufficient"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class NewsRecord:
    ticker: str
    headline: str = ""
    published_at: Optional[str] = None
    source: str = "unknown"
    url_or_id: Optional[str] = None
    sentiment: Optional[float] = None
    confidence: str = "Low"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FilingRecord:
    ticker: str
    form_type: str = ""
    accession_number: Optional[str] = None
    filing_date: Optional[str] = None
    period: Optional[str] = None
    source: str = "sec_edgar"
    confidence: str = "Insufficient"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MacroRecord:
    series_id: str
    value: Optional[float] = None
    observation_date: Optional[str] = None
    vintage_date: Optional[str] = None
    source: str = "unknown"
    confidence: str = "Low"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SourceProvenance:
    field_name: str
    primary_source: str = "unknown"
    fallback_sources: List[str] = field(default_factory=list)
    source_count: int = 0
    agreement_status: str = "Missing"
    confidence_score: float = 0.0
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
