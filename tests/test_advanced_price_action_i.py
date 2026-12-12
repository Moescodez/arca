from __future__ import annotations

from src.research.advanced_price_action.agent_inventory import build_agent_inventory
from src.research.advanced_price_action.integration import _holm
import json
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_integration_uses_unique_roles_and_holm_correction() -> None:
    inventory = build_agent_inventory()
    assert inventory["selected_role_ids_unique"] is True
    assert inventory["new_agents_created"] == 0
    rows = [
        {"bootstrap_sign_p": 0.01, "minimum_sample_met": True},
        {"bootstrap_sign_p": 0.04, "minimum_sample_met": True},
    ]
    _holm(rows)
    assert rows[0]["holm_adjusted_p"] == 0.02
    assert rows[1]["holm_adjusted_p"] == 0.04


def test_stage4_attribution_does_not_create_a_strategy_variant() -> None:
    result = json.loads((REPORT_ROOT / "i_research_integration/v2_stage4/results.json").read_text())
    assert result["trades_attributed"] == 181
    assert result["new_strategy_or_exit_variants_run"] == 0
    assert result["robust_associations"] == 0
    assert result["validation_and_holdout_accessed"] is False

