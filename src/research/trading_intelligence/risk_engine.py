"""Risk management engine (research-only, no execution)."""

from __future__ import annotations

from typing import List, Optional

from configs.settings import MAX_RISK_PER_TRADE_PCT, PAPER_ACCOUNT_SIZE

from .models import RiskManagementResult


def evaluate_risk_management(
    ticker: str,
    *,
    entry: Optional[float],
    stop: Optional[float],
    target: Optional[float],
    quality_grade: str,
) -> RiskManagementResult:
    rejection_reasons: List[str] = []
    if entry is None or stop is None or target is None:
        rejection_reasons.append("entry_stop_target_required")
        return RiskManagementResult(
            ticker=ticker,
            risk_score=0.0,
            approved=False,
            rejection_reasons=rejection_reasons,
            risk_per_share=None,
            reward_per_share=None,
            rr_ratio=None,
            stop_distance_pct=None,
            suggested_position_size=0,
        )

    risk_per_share = abs(entry - stop)
    reward_per_share = abs(target - entry)
    rr_ratio = (reward_per_share / risk_per_share) if risk_per_share > 0 else None
    stop_distance_pct = (risk_per_share / entry * 100.0) if entry > 0 else None

    if rr_ratio is None or rr_ratio < 1.5:
        rejection_reasons.append("rr_below_1_5")
    if stop_distance_pct is None or stop_distance_pct > 15.0:
        rejection_reasons.append("stop_distance_above_15pct")
    if quality_grade not in ("A", "B"):
        rejection_reasons.append("grade_below_b")

    approved = len(rejection_reasons) == 0
    risk_score = 100.0
    if rr_ratio is not None:
        risk_score = min(risk_score, max(0.0, rr_ratio / 3.0 * 100.0))
    if stop_distance_pct is not None and stop_distance_pct > 0:
        stop_score = max(0.0, 100.0 - (stop_distance_pct / 15.0) * 100.0)
        risk_score = min(risk_score, stop_score)
    if quality_grade == "C":
        risk_score *= 0.7
    if quality_grade == "No Trade":
        risk_score = 0.0

    capital_risk_budget = PAPER_ACCOUNT_SIZE * (MAX_RISK_PER_TRADE_PCT / 100.0)
    suggested_position_size = int(capital_risk_budget / risk_per_share) if risk_per_share > 0 and approved else 0

    return RiskManagementResult(
        ticker=ticker,
        risk_score=round(max(0.0, min(100.0, risk_score)), 1),
        approved=approved,
        rejection_reasons=rejection_reasons,
        risk_per_share=round(risk_per_share, 4),
        reward_per_share=round(reward_per_share, 4),
        rr_ratio=round(rr_ratio, 3) if rr_ratio is not None else None,
        stop_distance_pct=round(stop_distance_pct, 2) if stop_distance_pct is not None else None,
        suggested_position_size=max(0, suggested_position_size),
    )
