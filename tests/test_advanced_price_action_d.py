from __future__ import annotations

from src.research.advanced_price_action.agent_inventory import build_agent_inventory
from src.research.order_flow_capability import FEATURE_REQUIREMENTS
import json
from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_order_flow_is_deferred_and_true_flow_requires_non_bar_evidence() -> None:
    row = next(item for item in build_agent_inventory()["selected_agents"] if item["agent"] == "D")
    assert row["stage_status"] == "STAGE2_DEFERRED"
    assert FEATURE_REQUIREMENTS["aggressor_trade_delta"].order_flow_measurement is True
    assert set(FEATURE_REQUIREMENTS["aggressor_trade_delta"].required_streams) == {"trade", "quote"}


def test_stage2_order_flow_receipt_does_not_relabel_bar_proxies() -> None:
    receipt = json.loads((REPORT_ROOT / "d_order_flow/v1/capability.json").read_text())
    assert receipt["status"] == "BLOCKED_WITH_CURRENT_LOCAL_DATA"
    assert "never relabeled" in receipt["claim_boundary"]
    assert receipt["broker_execution_enabled"] is False

