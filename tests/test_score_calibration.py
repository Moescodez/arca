"""Phase C — score calibration and tier refinement tests."""

from __future__ import annotations

from src.opportunity.options_scoring import enrich_opportunity_scores
from src.opportunity.score_calibration import (
    build_blocked_reason_summary,
    enrich_score_calibration,
    should_override_backtest_avoid,
)
from src.opportunity.scoring import rank_opportunities
from src.opportunity.tiers import (
    TIER_AVOID,
    TIER_TRADE_READY,
    TIER_WATCHLIST,
    build_opportunity_tiers,
    classify_opportunity_tier,
    is_trade_ready,
)


def _base(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "data_confidence_score": 80,
        "current_price": 100.0,
        "technical_features": {
            "atr": 3.5,
            "volume_regime": "high",
            "trend_strength": 0.8,
        },
        "key_levels": {"support": [95.0], "resistance": [110.0]},
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False},
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "historical_false_breakout_rate": 30.0,
        "primary_trend": "bullish",
    }
    rec.update(overrides)
    return rec


class TestScoreCalibration:
    def test_bad_risk_not_trade_ready(self):
        rec = _base(risk_status="BAD_RISK", trade_allowed=False)
        ranked = rank_opportunities([rec])[0]
        assert not is_trade_ready(ranked)
        assert ranked["opportunity_tier"] != TIER_TRADE_READY

    def test_bad_risk_can_be_watchlist(self):
        rec = _base(risk_status="BAD_RISK", trade_allowed=False, setup_label="B")
        ranked = rank_opportunities([rec])[0]
        tiers = build_opportunity_tiers([ranked])
        assert tiers["trade_ready_opportunities"] == []
        assert tiers["watchlist_candidates"] or tiers["blocked_interesting"]
        assert ranked["risk_fixable"] is True

    def test_backtest_avoid_goes_to_avoid_unless_overridden(self):
        rec = _base(
            historical_dependability_label="AVOID",
            backtest_warning="AVOID",
            avoid_label="AVOID",
            trade_allowed=False,
        )
        ranked = rank_opportunities([rec])[0]
        assert ranked["opportunity_tier"] == TIER_AVOID
        assert not should_override_backtest_avoid(ranked)

    def test_backtest_avoid_can_be_overridden_for_dependable(self):
        rec = _base(
            historical_dependability_label="DEPENDABLE",
            backtest_warning="AVOID",
            avoid_label="AVOID",
            setup_label="A",
            trade_allowed=True,
        )
        assert should_override_backtest_avoid(rec)

    def test_valid_setup_scores_not_zero(self):
        rec = _base()
        ranked = rank_opportunities([rec])[0]
        assert ranked["trade_ready_score"] > 0
        assert ranked["watchlist_score"] > 0
        assert ranked["options_opportunity_score"] > 0
        assert ranked["opportunity_score"] > 0

    def test_blocked_reason_summary_present(self):
        rec = _base(trade_allowed=False, setup_label="A")
        rec.update(enrich_opportunity_scores(rec))
        rec["opportunity_tier"] = classify_opportunity_tier(rec)
        calibrated = enrich_score_calibration(rec)
        assert calibrated["blocked_reason_summary"]
        assert "Trade not allowed" in calibrated["blocked_reason_summary"]

    def test_rank_pipeline_includes_calibration_fields(self):
        rec = _base(trade_allowed=False, setup_label="C", risk_status="BAD_RISK")
        ranked = rank_opportunities([rec])[0]
        assert ranked.get("blocked_reason_summary")
        assert ranked.get("watchlist_note")
        assert ranked.get("risk_fixable") is True

    def test_watchlist_tier_uses_watchlist_score_for_display(self):
        rec = _base(trade_allowed=False, setup_label="C", risk_status="WARNING")
        ranked = rank_opportunities([rec])[0]
        if ranked["opportunity_tier"] == TIER_WATCHLIST:
            assert ranked["opportunity_score"] == ranked["watchlist_score"]
