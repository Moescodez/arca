"""Trade grading engine for trading intelligence."""

from __future__ import annotations

from typing import List

from .models import (
    RelativeStrengthResult,
    RiskManagementResult,
    TradeGradingResult,
    TrendAnalysisResult,
    VolumeConfirmationResult,
)


def score_to_grade(score: float, *, risk_approved: bool) -> str:
    if not risk_approved or score < 55:
        return "No Trade"
    if score >= 85:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    return "No Trade"


def quality_grade_from_non_risk_scores(
    trend_score: float,
    rs_score: float,
    volume_score: float,
) -> str:
    blended = (trend_score * 0.30) + (rs_score * 0.25) + (volume_score * 0.20)
    normalized = blended / 0.75
    if normalized >= 85:
        return "A"
    if normalized >= 70:
        return "B"
    if normalized >= 55:
        return "C"
    return "No Trade"


def grade_trade(
    ticker: str,
    trend: TrendAnalysisResult,
    rs: RelativeStrengthResult,
    volume: VolumeConfirmationResult,
    risk: RiskManagementResult,
) -> TradeGradingResult:
    final_score = (
        (trend.trend_score * 0.30)
        + (rs.relative_strength_score * 0.25)
        + (volume.volume_score * 0.20)
        + (risk.risk_score * 0.25)
    )
    final_score = round(final_score, 1)
    final_grade = score_to_grade(final_score, risk_approved=risk.approved)

    failed: List[str] = []
    failed.extend(trend.failed_conditions)
    failed.extend(rs.failed_conditions)
    failed.extend(volume.failed_conditions)
    failed.extend(risk.rejection_reasons)

    if final_grade in ("A", "B"):
        next_action = "review_for_research_queue"
    elif final_grade == "C":
        next_action = "watchlist_wait_for_confirmation"
    else:
        next_action = "reject_and_reassess"

    explanation = (
        f"Trend {trend.trend_score:.1f}, RS {rs.relative_strength_score:.1f}, "
        f"Volume {volume.volume_score:.1f}, Risk {risk.risk_score:.1f} -> "
        f"Final {final_score:.1f} ({final_grade})"
    )
    if not risk.approved:
        explanation += " | Risk gate failed"

    return TradeGradingResult(
        ticker=ticker,
        final_score=final_score,
        final_grade=final_grade,
        explanation=explanation,
        failed_conditions=sorted(set(failed)),
        next_action=next_action,
    )
