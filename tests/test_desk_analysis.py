"""Desk drill-down analysis tests."""

from __future__ import annotations

from unittest.mock import patch

from src.research.desk_analysis import build_desk_detail, build_header_stat_details


def test_backtest_desk_probability_from_strategy_artifact():
    record = {
        "ticker": "PLTR",
        "analyst_reports": {},
    }
    with patch("src.research.desk_analysis.load_artifact") as load:
        load.side_effect = lambda sym, name: {
            "strategy_backtests.json": {
                "historical_success_rate": 0.25,
                "historical_sample_size": 20,
                "backtest_edge_label": "WEAK",
                "matched_rules": ["setup_grade_A"],
                "failed_rules": ["rr_below_threshold"],
            }
        }.get(name)
        detail = build_desk_detail("backtest", record, status="present")

    assert detail["probability_pct"] == 25.0
    assert detail["probability_display"] == "25.0%"
    assert detail["sample_size"] == 20
    assert "setup_grade_A" in detail["analysis"]


def test_header_stat_details_include_research_status():
    record = {"ticker": "PLTR", "analyst_reports": {}}
    overview = {"final_research_status": "Blocked Candidate", "classification": "Avoid / Poor Evidence"}
    with patch("src.research.desk_analysis.load_artifact") as load:
        load.return_value = {"historical_success_rate": 0.25, "historical_sample_size": 20}
        stats = build_header_stat_details(record, overview)

    assert stats["research_status"]["probability_pct"] == 25.0
    assert "Blocked Candidate" in stats["research_status"]["analysis"]
