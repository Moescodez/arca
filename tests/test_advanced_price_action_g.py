from __future__ import annotations

from src.research.advanced_price_action.agent_inventory import build_agent_inventory
import json
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_chart_pattern_agent_is_stage3_and_not_new() -> None:
    row = next(item for item in build_agent_inventory()["selected_agents"] if item["agent"] == "G")
    assert row["responsibility"] == "Chart Patterns"
    assert row["stage_status"] == "STAGE3_DEFERRED"
    assert row["new_agent_created"] is False


def test_stage3_chart_pattern_results_are_confirmed_only() -> None:
    result = json.loads((REPORT_ROOT / "stage3_results.json").read_text())
    assert result["chart_patterns"]["events"] == result["chart_patterns"]["labels"]
    assert result["chart_patterns"]["comparisons"] == 22
    assert result["chart_patterns"]["robust_associations"] == 0

