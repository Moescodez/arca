"""Promotion path diagnostics tests."""

from __future__ import annotations

from src.research.diagnose_promotion_path import diagnose_promotion_for_record


def test_promotion_path_reports_blocks_for_avoid():
    record = {
        "ticker": "TEST",
        "trade_bias": "watch",
        "research_classification": "Avoid / Poor Evidence",
        "data_status": "OK",
        "current_price": 100.0,
        "risk_plan": {
            "target_price": 105.0,
            "invalidation_price": 96.0,
            "estimated_rr": 0.5,
            "risk_plan_type": "diagnostic_only",
            "risk_label": "BAD_RISK",
        },
        "target_price": 105.0,
        "invalidation_price": 96.0,
        "estimated_rr": 0.5,
        "risk_plan_type": "diagnostic_only",
        "risk_label": "BAD_RISK",
        "historical_dependability_label": "WEAK",
        "analyst_reports": {
            "backtest": {"backtest_edge_label": "WEAK"},
            "research_board": {"research_classification": "Avoid / Poor Evidence"},
        },
    }
    diag = diagnose_promotion_for_record(record)
    assert diag["top5_qualified"] is False
    blocks = diag.get("top5_blocks") or []
    assert blocks
    assert diag.get("next_steps")
