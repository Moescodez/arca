from __future__ import annotations

import json

from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT


def test_retracement_hypotheses_remain_development_only() -> None:
    path = REPORT_ROOT / "i_research_integration/v1/hypothesis_comparisons.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["validation_and_holdout_accessed"] is False
    assert result["robust_development_associations"] == 0
    assert all(row["evidence_status"] != "CONFIRMED_EDGE" for row in result["comparisons"])

