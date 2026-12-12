"""
Opportunity score v1.1 — Phase 16.1 calibration with trade-ready gate penalties.
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.opportunity.tiers import (
    _rr_value,
    is_backtest_avoid,
    is_invalidation_too_far,
    is_trade_ready,
)

GRADE_POINTS = {"A": 40.0, "B": 30.0, "C": 15.0, "No Trade": 0.0}
DATA_POINTS = {"OK": 15.0, "WARNING": 8.0, "BAD_DATA": -20.0}
RISK_POINTS = {"OK": 15.0, "WARNING": 5.0, "BAD_RISK": -25.0}
RR_QUALITY_POINTS = {"GOOD": 10.0, "OK": 5.0, "BAD": -20.0, "MISSING": -5.0}
DEPENDABILITY_POINTS = {
    "DEPENDABLE": 15.0,
    "DEVELOPING": 10.0,
    "PROMISING": 7.0,
    "WEAK": -5.0,
    "AVOID": -30.0,
    "INSUFFICIENT": 0.0,
}


def compute_opportunity_score(record: Dict[str, Any]) -> float:
    """Return 0–100 opportunity score for one scan record."""
    grade = record.get("setup_label", "No Trade")
    score = GRADE_POINTS.get(grade, 0.0)
    score += DATA_POINTS.get(str(record.get("data_status", "")), 0.0)
    score += RISK_POINTS.get(str(record.get("risk_status", "")), 0.0)

    if record.get("trade_allowed"):
        score += 10.0
    else:
        score -= 25.0

    label = str(record.get("historical_dependability_label") or record.get("dependability_label") or "")
    score += DEPENDABILITY_POINTS.get(label, 0.0)

    if is_backtest_avoid(record):
        score -= 30.0

    fb = record.get("historical_false_breakout_rate")
    if fb is not None:
        score -= min(float(fb), 60.0) * 0.12

    rp = record.get("risk_plan") or {}
    rr_quality = rp.get("rr_quality") or record.get("rr_quality") or "MISSING"
    score += RR_QUALITY_POINTS.get(str(rr_quality), 0.0)

    rr = _rr_value(record)
    if rr is not None and rr < 1.5:
        score -= 15.0

    if is_invalidation_too_far(record):
        score -= 15.0

    confidence = record.get("data_confidence_score")
    if confidence is not None:
        score += min(float(confidence), 100.0) * 0.06

    if is_trade_ready(record):
        score += 8.0

    try:
        from src.strategy.company_evaluation import company_opportunity_adjust

        score += company_opportunity_adjust(record)
    except Exception:
        pass

    try:
        from src.strategy.catalyst_intelligence import catalyst_opportunity_adjust

        score += catalyst_opportunity_adjust(record)
    except Exception:
        pass

    return round(max(0.0, min(score, 100.0)), 2)


def rank_opportunities(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Assign opportunity scores, tiers, ranks, and Phase B/C enrichment."""
    from src.opportunity.analyst_reports import enrich_analyst_reports
    from src.opportunity.decision_summary import build_decision_summary
    from src.strategy.company_evaluation import enrich_company_evaluation
    from src.strategy.catalyst_intelligence import enrich_catalyst_intelligence
    from src.strategy.catalyst_research_engine import enrich_catalyst_research
    from src.strategy.quartr_research import enrich_quartr_research
    from src.strategy.move_attribution import enrich_move_attribution
    from src.opportunity.discount_zone import enrich_discount_zone
    from src.opportunity.options_scoring import enrich_opportunity_scores
    from src.opportunity.score_calibration import enrich_score_calibration
    from src.opportunity.setup_style import enrich_setup_style
    from src.opportunity.tiers import classify_opportunity_tier

    scored = []
    for record in records:
        rec = dict(record)
        rec.update(enrich_discount_zone(rec))
        from src.strategy.technical_analyst import apply_technical_blueprint

        rec.update(apply_technical_blueprint(rec))
        rec.update(enrich_company_evaluation(rec))
        rec.update(enrich_catalyst_intelligence(rec))
        from src.strategy.sec_catalyst_enrichment import enrich_sec_document_context

        rec.update(enrich_sec_document_context(rec))
        rec.update(enrich_quartr_research(rec))
        rec.update(enrich_catalyst_research(rec))
        from src.strategy.catalyst_intelligence import refresh_earnings_reaction_fields

        rec.update(refresh_earnings_reaction_fields(rec))
        from src.strategy.fundamentals_analyst import refresh_fundamentals_after_catalyst_research

        rec.update(refresh_fundamentals_after_catalyst_research(rec))
        rec.update(enrich_move_attribution(rec))
        from src.strategy.catalyst_quartr_analyst import apply_catalyst_quartr_blueprint

        rec.update(apply_catalyst_quartr_blueprint(rec))
        rec.update(enrich_opportunity_scores(rec))
        rec["opportunity_tier"] = classify_opportunity_tier(rec)
        rec.update(enrich_score_calibration(rec))
        rec.update(enrich_setup_style(rec))
        from src.opportunity.watch_reason_tracker import enrich_watch_reason_tracker
        from src.opportunity.confidence_scoring import enrich_confidence_scoring
        from src.opportunity.options_chain_checklist import enrich_options_chain_checklist
        from src.opportunity.backtest_validation import enrich_backtest_validation

        rec.update(enrich_watch_reason_tracker(rec))
        rec.update(enrich_confidence_scoring(rec))
        rec.update(enrich_options_chain_checklist(rec))
        rec.update(enrich_backtest_validation(rec))
        rec["decision_summary"] = build_decision_summary(rec)
        rec.update(enrich_analyst_reports(rec))
        scored.append(rec)

    tier_rank = {
        "Trade-Ready Opportunities": 0,
        "Watchlist Candidates": 1,
        "Options Ideas To Monitor": 2,
        "Blocked But Interesting": 3,
        "Avoid / Weak Setups": 4,
    }

    scored.sort(
        key=lambda r: (
            tier_rank.get(r.get("opportunity_tier", ""), 9),
            -float(r.get("opportunity_score") or 0),
            -{"A": 4, "B": 3, "C": 2, "No Trade": 1}.get(r.get("setup_label", "No Trade"), 0),
            r.get("ticker", ""),
        )
    )
    for idx, rec in enumerate(scored, start=1):
        rec["opportunity_rank"] = idx
    return scored
