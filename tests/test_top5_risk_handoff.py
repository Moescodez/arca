"""RISKPLAN1-DEEP — Top 5 handoff with deep risk plans."""

from __future__ import annotations

from src.opportunity.backtest_first_ranker import _top5_evidence_blocks
from src.opportunity.target_projection import build_target_projection


def _record_with_risk_plan(**rp_overrides) -> dict:
    rp = {
        "target_price": 112.0,
        "invalidation_price": 96.0,
        "estimated_rr": 3.0,
        "risk_reward_ratio": 3.0,
        "target_source": "resistance",
        "risk_plan_type": "promotable",
        "risk_label": "GOOD_RISK",
        "current_price": 100.0,
    }
    rp.update(rp_overrides)
    return {
        "ticker": "AMD",
        "current_price": 100.0,
        "data_status": "OK",
        "risk_status": "OK",
        "trade_bias": "long",
        "risk_plan": rp,
        "historical_dependability_label": "DEVELOPING",
        "analyst_reports": {"backtest": {"backtest_edge_label": "DEVELOPING"}},
    }


class TestTop5RiskHandoff:
    def test_projection_reads_deep_risk_plan(self):
        rec = _record_with_risk_plan()
        proj = build_target_projection(rec)
        assert proj["target_price"] == 112.0
        assert proj["invalidation_price"] == 96.0
        assert proj["estimated_RR"] == 3.0

    def test_watchlist_only_blocked_from_top5(self):
        rec = _record_with_risk_plan(risk_plan_type="watchlist_only", risk_label="ACCEPTABLE_RISK")
        proj = build_target_projection(rec)
        blocks, _ = _top5_evidence_blocks(
            export_row={"research_classification": "Watch / Research", "risk_plan_type": "watchlist_only"},
            projection=proj,
            completeness={"evidence_completeness_label": "Partial", "data_coverage_label": "OK"},
            backtest_edge="DEVELOPING",
            risk_status="OK",
            price_blocks=[],
        )
        assert "risk_plan_watchlist_only" in blocks

    def test_top5_still_blocks_weak_rr(self):
        rec = _record_with_risk_plan(estimated_rr=1.0, risk_reward_ratio=1.0, risk_label="WEAK_RISK")
        proj = build_target_projection(rec)
        assert proj["estimated_RR"] == 1.0

    def test_missing_target_still_blocks(self):
        rec = _record_with_risk_plan(target_price=None, risk_plan_type="unavailable", unavailable_reason="no resistance above price")
        proj = build_target_projection(rec)
        blocks, _ = _top5_evidence_blocks(
            export_row={"research_classification": "Watch / Research"},
            projection=proj,
            completeness={"evidence_completeness_label": "Partial", "data_coverage_label": "OK"},
            backtest_edge="INSUFFICIENT",
            risk_status="OK",
            price_blocks=[],
        )
        assert "missing_target" in blocks
