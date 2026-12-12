"""V1 Trading Intelligence typed models (research-only)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class TrendAnalysisResult:
    ticker: str
    trend_score: float
    is_stage_2: bool
    failed_conditions: List[str]
    condition_results: Dict[str, bool]
    price: float
    sma_50: Optional[float]
    sma_150: Optional[float]
    sma_200: Optional[float]
    sma_200_slope_20d: Optional[float]
    above_52w_low_pct: Optional[float]
    from_52w_high_pct: Optional[float]


@dataclass
class RelativeStrengthResult:
    ticker: str
    relative_strength_score: float
    rank: int
    percentile: float
    return_3m_pct: Optional[float]
    return_6m_pct: Optional[float]
    return_12m_pct: Optional[float]
    weighted_return_pct: float
    failed_conditions: List[str] = field(default_factory=list)


@dataclass
class VolumeConfirmationResult:
    ticker: str
    volume_score: float
    breakout_volume_confirmed: bool
    accumulation_days: int
    distribution_days: int
    avg_volume_20d: Optional[float]
    breakout_volume_ratio: Optional[float]
    failed_conditions: List[str] = field(default_factory=list)


@dataclass
class RiskManagementResult:
    ticker: str
    risk_score: float
    approved: bool
    rejection_reasons: List[str]
    risk_per_share: Optional[float]
    reward_per_share: Optional[float]
    rr_ratio: Optional[float]
    stop_distance_pct: Optional[float]
    suggested_position_size: int


@dataclass
class TradeGradingResult:
    ticker: str
    final_score: float
    final_grade: str
    explanation: str
    failed_conditions: List[str]
    next_action: str


@dataclass
class TradingIntelligenceScanRow:
    ticker: str
    timestamp: str
    trend: TrendAnalysisResult
    relative_strength: RelativeStrengthResult
    volume: VolumeConfirmationResult
    risk: RiskManagementResult
    grade: TradeGradingResult
    approved: bool
    rejection_reasons: List[str]
    notes: str
    research_only: bool = True
