"""Selection gates and concise report for frozen futures candidates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.backtest.futures_candidate_reference import verify_candidate_ledger


def evaluate_candidates() -> dict[str, Any]:
    report_path = REPORT_ROOT / "futures_candidate_backtests.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    verification = verify_candidate_ledger()
    decisions = []
    for candidate_id, candidate in report["results"].items():
        for product, result in candidate["products"].items():
            development, validation = result["development"], result["validation"]
            stress = result["sensitivity"]["stress_2_ticks_7_50_usd"]
            checks = {
                "minimum_100_visible_trades": development["trades"] + validation["trades"] >= 100,
                "positive_development_expectancy": (development["net_expectancy_r"] or 0) > 0,
                "positive_validation_expectancy": (validation["net_expectancy_r"] or 0) > 0,
                "validation_profit_factor_at_least_1_2": (validation["profit_factor"] or 0) >= 1.20,
                "positive_stress_expectancy": (stress["net_expectancy_r"] or 0) > 0,
                # Legacy reports have no compliance status and therefore cannot
                # establish survival.  Only the versioned v2 receipt can pass.
                "funded_account_survived": result["diagnostics"].get("account_compliance_status") == "SURVIVED",
                "independent_exhaustive_signal_reproduction": verification["independent_signal_generation"],
                "familywise_multiple_test_evidence": False,
            }
            decisions.append({"candidate_id": candidate_id, "product": product,
                              "eligible": all(checks.values()), "checks": checks})
    payload = {
        "schema_version": "futures_candidate_selection_v1",
        "multiple_testing_policy": "Six candidate-product hypotheses; family-wise alpha 0.05 requires alpha <= 0.00833 per test. No test reached the preregistered sample floor, so inferential promotion was not attempted.",
        "decisions": decisions,
        "selected_for_holdout": None,
        "holdout_status": "SEALED_NOT_EVALUATED",
        "independent_verification": verification,
        "broker_execution_enabled": False,
    }
    output = REPORT_ROOT / "futures_candidate_selection.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(evaluate_candidates(), indent=2))
