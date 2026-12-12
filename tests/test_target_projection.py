"""Tests for PD1C target projection."""

from src.opportunity.target_projection import build_target_projection


def test_no_target_if_no_valid_structure():
    out = build_target_projection({"ticker": "AMD"})
    assert out["target_price"] is None
    assert "No estimated target" in out["projection_warning"]


def test_target_from_risk_plan():
    rec = {
        "ticker": "NVDA",
        "risk_plan": {
            "current_price": 100.0,
            "target_price": 120.0,
            "target_source": "resistance",
            "target_quality": "OK",
            "invalidation_price": 92.0,
            "invalidation_distance_pct": 8.0,
            "risk_reward_ratio": 2.5,
        },
        "historical_dependability_label": "DEVELOPING",
    }
    out = build_target_projection(rec)
    assert out["target_price"] == 120.0
    assert out["distance_to_target_pct"] == 20.0
    assert out["estimated_RR"] == 2.5


def test_backtest_avoid_blocks_promotion():
    rec = {
        "risk_plan": {"current_price": 50, "target_price": 60, "target_quality": "OK"},
        "historical_dependability_label": "AVOID",
    }
    out = build_target_projection(rec)
    assert out["backtest_edge_blocks_promotion"] is True


def test_poor_rr_flagged():
    rec = {
        "risk_plan": {
            "current_price": 100,
            "target_price": 105,
            "target_quality": "OK",
            "risk_reward_ratio": 1.0,
            "invalidation_price": 95,
        },
    }
    out = build_target_projection(rec)
    assert "Poor estimated R/R" in out["projection_warning"]
