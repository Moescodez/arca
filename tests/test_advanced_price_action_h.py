from __future__ import annotations

import json

from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.trade_management import _round_to_tick


def test_trade_management_matches_native_fixed_3r_reference() -> None:
    result = json.loads(
        (REPORT_ROOT / "h_trade_management/v1/results.json").read_text(encoding="utf-8")
    )
    parity = result["fixed_3r_reference_parity"]
    assert parity["trades"] == 181
    assert parity["exact_exit_timestamp_matches"] == 181
    assert parity["exact_exit_price_matches"] == 181
    assert parity["maximum_absolute_pnl_difference"] == 0
    assert _round_to_tick(2029.9999999999998) == 2030.0

