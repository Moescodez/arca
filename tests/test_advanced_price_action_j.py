from __future__ import annotations

import json

from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_independent_reference_receipt_passes() -> None:
    result = json.loads(
        (REPORT_ROOT / "j_independent_verification/v1/reference_verification.json")
        .read_text(encoding="utf-8")
    )
    assert result["passed"] is True
    assert result["pivot_reference"]["matches"] is True
    assert result["relative_volume_samples_pass"] is True
    assert result["validation_and_holdout_accessed"] is False


def test_stage234_independent_reference_receipt_passes() -> None:
    result = json.loads(
        (REPORT_ROOT / "j_independent_verification/v2_stage234/verification_receipt.json")
        .read_text(encoding="utf-8")
    )
    assert result["passed"] is True
    assert result["registry_preregistrations"] == 108
    assert result["stage4_trade_reference"]["trade_set_exact"] is True
    assert result["validation_and_holdout_accessed"] is False

