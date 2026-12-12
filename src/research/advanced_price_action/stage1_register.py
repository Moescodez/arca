"""Preregister and later attach outcomes for bounded Stage 1 studies."""

from __future__ import annotations

from typing import Any

from src.research.advanced_price_action.stage1_spec import FROZEN_AT, build_stage1_spec
from src.research.experiment_registry import register_experiment, record_spec_experiment_outcome


def experiment_rows() -> list[dict[str, Any]]:
    spec = build_stage1_spec()
    rows = []
    for product in spec["instruments"]:
        for minutes in spec["timeframes_minutes"]:
            timeframe = "1d" if minutes == 390 else "1h" if minutes == 60 else f"{minutes}m"
            rows.extend([
                {"strategy_id": f"apa-stage1-trend-duration-{product}-{timeframe}-v1",
                 "hypothesis": "Causally established trend episodes have measurable, right-censor-aware duration and retracement distributions",
                 "domain": "trend_lifecycle", "hypothesis_id": "trend_duration_v1",
                 "product": product, "timeframe": timeframe},
                {"strategy_id": f"apa-stage1-retracement-volume-{product}-{timeframe}-v1",
                 "hypothesis": spec["hypotheses"][0]["prediction"],
                 "domain": "retracement_reversal", "hypothesis_id": spec["hypotheses"][0]["id"],
                 "product": product, "timeframe": timeframe},
                {"strategy_id": f"apa-stage1-ordinary-pullback-{product}-{timeframe}-v1",
                 "hypothesis": spec["hypotheses"][1]["prediction"],
                 "domain": "retracement_reversal", "hypothesis_id": spec["hypotheses"][1]["id"],
                 "product": product, "timeframe": timeframe},
            ])
    for variant in spec["trade_management"]["variants"]:
        rows.append({
            "strategy_id": f"apa-stage1-exit-{variant.lower().replace('_', '-')}-M2K-1m-v1",
            "hypothesis": spec["hypotheses"][2]["prediction"],
            "domain": "trade_management", "hypothesis_id": spec["hypotheses"][2]["id"],
            "product": "M2K", "timeframe": "1m", "variant": variant,
        })
    return rows


def register_stage1() -> dict[str, Any]:
    spec = build_stage1_spec()
    added = 0
    rows = experiment_rows()
    for row in rows:
        parameters = {**row, "stage1_spec_sha256": spec["spec_sha256"],
                      "validation_and_holdout_accessed": False}
        added += register_experiment(
            hypothesis=row["hypothesis"], strategy_id=row["strategy_id"],
            spec_sha256=spec["spec_sha256"], parameters=parameters,
            instrument=row["product"], timeframe=row["timeframe"],
            partition=spec["research_partition"], status="PREREGISTERED_EXPLORATORY",
            timestamp=FROZEN_AT,
            outcome=None, source="src/research/advanced_price_action/stage1_spec.py",
        )
    return {"declared": len(rows), "added": added, "spec_sha256": spec["spec_sha256"]}


def record_price_research_outcomes(
    result: dict[str, Any], *, recorded_at: str,
    integration_comparisons: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    spec = result["spec"]
    trend: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in result["trend_summary"]:
        trend.setdefault((item["instrument"], item["timeframe"]), []).append(item)
    retracement = result["retracement_summary"]
    recorded = 0
    for row in experiment_rows():
        if row["domain"] == "trade_management":
            continue
        if row["domain"] == "trend_lifecycle":
            groups = trend.get((row["product"], row["timeframe"]), [])
            outcome = {"groups": groups, "group_count": len(groups),
                       "evidence_status": "INSUFFICIENT_EVIDENCE" if not groups else "DEVELOPMENT_DESCRIPTIVE"}
        else:
            relevant = [item for item in retracement
                        if item["instrument"] == row["product"] and item["timeframe"] == row["timeframe"]]
            direct = [item for item in (integration_comparisons or [])
                      if item["instrument"] == row["product"]
                      and item["timeframe"] == row["timeframe"]
                      and item["comparison_id"] == row["hypothesis_id"]]
            outcome = {"groups": relevant, "group_count": len(relevant),
                       "preregistered_direct_comparison": direct[0] if direct else None,
                       "evidence_status": "INSUFFICIENT_EVIDENCE" if not relevant else "DEVELOPMENT_DESCRIPTIVE"}
        recorded += record_spec_experiment_outcome(
            strategy_id=row["strategy_id"], spec_sha256=spec["spec_sha256"],
            outcome={**outcome, "validation_and_holdout_accessed": False},
            status="DEVELOPMENT_EXPLORATORY_COMPLETE",
            source="reports/futures/advanced_price_action/stage1_manifest.json",
            recorded_at=recorded_at,
        )
    return {"recorded": recorded}


def record_trade_management_outcomes(result: dict[str, Any], *, recorded_at: str) -> dict[str, int]:
    spec = build_stage1_spec()
    baseline = result["simulated_results"]["FIXED_3R"]
    recorded = 0
    for row in experiment_rows():
        if row["domain"] != "trade_management":
            continue
        metrics = result["simulated_results"][row["variant"]]
        if row["variant"] == "FIXED_3R":
            disposition = "REFERENCE_BASELINE"
        elif metrics["net_pnl_usd"] < baseline["net_pnl_usd"]:
            disposition = "EVIDENCE_OF_DETERIORATION"
        else:
            disposition = "NO_DEMONSTRATED_IMPROVEMENT"
        compact = {
            key: metrics[key] for key in (
                "net_pnl_usd", "trades", "win_rate", "profit_factor", "average_r",
                "maximum_drawdown_usd", "average_duration_minutes",
                "mean_mfe_capture_fraction", "mean_giveback_usd",
            )
        }
        compact["topstep_50k"] = {
            key: metrics["topstep_50k"][key] for key in (
                "minimum_mll_buffer_usd", "survived_full_historical_path",
                "combine_completed_before_disqualification",
            )
        }
        compact.update({
            "disposition": disposition,
            "eligible_complete_data_entries": result["eligible_complete_data_entries"],
            "excluded_incomplete_data_entries": result["excluded_incomplete_data_entries"],
            "fixed_3r_reference_parity": result["fixed_3r_reference_parity"],
            "validation_and_holdout_accessed": False,
        })
        recorded += record_spec_experiment_outcome(
            strategy_id=row["strategy_id"], spec_sha256=spec["spec_sha256"],
            outcome=compact, status="DEVELOPMENT_EXPLORATORY_COMPLETE",
            source="reports/futures/advanced_price_action/h_trade_management/v1/results.json",
            recorded_at=recorded_at,
        )
    return {"recorded": recorded}


if __name__ == "__main__":
    print(register_stage1())
