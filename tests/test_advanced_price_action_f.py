from __future__ import annotations

from src.research.advanced_price_action.agent_inventory import build_agent_inventory
import json
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_candlestick_agent_does_not_claim_stage1_activation() -> None:
    row = next(item for item in build_agent_inventory()["selected_agents"] if item["agent"] == "F")
    assert row["responsibility"] == "Candlestick Formations"
    assert row["stage_status"] == "STAGE2_DEFERRED"


def test_stage3_candlestick_outputs_keep_labels_separate() -> None:
    result = json.loads((REPORT_ROOT / "stage3_results.json").read_text())
    assert result["candlesticks"]["events"] == result["candlesticks"]["labels"]
    assert result["candlesticks"]["comparisons"] == 36
    assert result["candlesticks"]["robust_associations"] == 0

