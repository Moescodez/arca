"""Tests for research board record merge helper."""

from __future__ import annotations

import json

from src.opportunity.research_board_export import merge_records_into_board_file


def test_merge_records_into_board_file_updates_risk_plan(tmp_path):
    board = tmp_path / "research_board_full_test.json"
    board.write_text(
        json.dumps(
            {
                "generated_at": "2026-06-13",
                "record_count": 1,
                "records": [{"ticker": "PLTR", "data_status": "OK", "current_price": 100.0}],
            }
        ),
        encoding="utf-8",
    )
    merge_records_into_board_file(
        board,
        [
            {
                "ticker": "PLTR",
                "risk_plan": {"target_price": 120.0, "invalidation_price": 95.0, "risk_plan_type": "diagnostic_only"},
                "target_price": 120.0,
            }
        ],
    )
    data = json.loads(board.read_text(encoding="utf-8"))
    rec = data["records"][0]
    assert rec["target_price"] == 120.0
    assert rec["risk_plan"]["risk_plan_type"] == "diagnostic_only"
