from __future__ import annotations

from src.research.advanced_price_action.agent_inventory import build_agent_inventory
import json
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_levels_agent_has_one_deferred_domain_and_namespace() -> None:
    row = next(item for item in build_agent_inventory()["selected_agents"] if item["agent"] == "E")
    assert row["responsibility"] == "Levels & EMAs"
    assert row["stage_status"] == "STAGE2_DEFERRED"
    assert row["new_agent_created"] is False


def test_stage2_level_results_cover_registered_comparisons() -> None:
    result = json.loads((REPORT_ROOT / "e_levels_and_emas/v1/results.json").read_text())
    assert result["events"] == result["outcome_labels"]
    assert result["comparisons"] == 48
    assert result["robust_associations"] == 0
    assert result["reconciliation"]["difference"] == 5

