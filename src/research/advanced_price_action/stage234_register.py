"""Append-only preregistration and outcome attachment for Stages 2–4."""

from __future__ import annotations

from typing import Any

from src.research.advanced_price_action.stage234_spec import FROZEN_AT, build_stage234_spec
from src.research.experiment_registry import register_experiment, record_spec_experiment_outcome


def experiment_rows() -> list[dict[str, Any]]:
    spec = build_stage234_spec()
    rows: list[dict[str, Any]] = []
    for product in spec["products"]:
        for level in spec["stage2"]["levels"]:
            for family in spec["stage2"]["event_families"]:
                rows.append({
                    "strategy_id": f"apa-stage2-{product}-5m-{level.lower()}-{family.lower()}-v1",
                    "hypothesis": f"{family} at causal {level} zones has incremental directional information",
                    "domain": "stage2_market_structure", "product": product,
                    "timeframe": "5m", "level": level, "family": family,
                })
    rows.append({
        "strategy_id": "apa-stage2-order-flow-capability-v1",
        "hypothesis": "Current authorized local evidence supports genuine historical order-flow measurement",
        "domain": "stage2_order_flow", "product": "RTY,M2K", "timeframe": "tick/depth",
    })
    for product in spec["products"]:
        for minutes in spec["stage3"]["timeframes_minutes"]:
            for pattern in spec["stage3"]["candle_patterns"]:
                rows.append({
                    "strategy_id": f"apa-stage3-candle-{product}-{minutes}m-{pattern.lower()}-v1",
                    "hypothesis": f"Causally confirmed {pattern} adds directional information versus matched non-pattern bars",
                    "domain": "stage3_candlestick", "product": product,
                    "timeframe": f"{minutes}m", "pattern": pattern,
                })
        for pattern in spec["stage3"]["chart_patterns"]:
            rows.append({
                "strategy_id": f"apa-stage3-chart-{product}-5m-{pattern.lower()}-v1",
                "hypothesis": f"Causally confirmed {pattern} breakout adds directional information versus matched controls",
                "domain": "stage3_chart_pattern", "product": product,
                "timeframe": "5m", "pattern": pattern,
            })
    rows.append({
        "strategy_id": "apa-stage4-m2k-fixed-q2-feature-attribution-v1",
        "hypothesis": "One or more preregistered causal Stage 2/3 features explain fixed-entry M2K outcome variation",
        "domain": "stage4_integration", "product": "M2K", "timeframe": "1m-entry/5m-context",
    })
    return rows


def register_stage234() -> dict[str, Any]:
    spec = build_stage234_spec()
    added = 0
    for row in experiment_rows():
        parameters = {**row, "stage234_spec_sha256": spec["spec_sha256"],
                      "validation_and_holdout_accessed": False}
        added += register_experiment(
            hypothesis=row["hypothesis"], strategy_id=row["strategy_id"],
            spec_sha256=spec["spec_sha256"], parameters=parameters,
            instrument=row["product"], timeframe=row["timeframe"],
            partition=spec["research_partition"], status="PREREGISTERED_EXPLORATORY",
            timestamp=FROZEN_AT, outcome=None,
            source="src/research/advanced_price_action/stage234_spec.py",
        )
    return {"declared": len(experiment_rows()), "added": added,
            "spec_sha256": spec["spec_sha256"]}


def record_outcomes(outcomes: dict[str, dict[str, Any]], *, recorded_at: str) -> dict[str, int]:
    spec = build_stage234_spec()
    recorded = 0
    for row in experiment_rows():
        outcome = outcomes.get(row["strategy_id"], {
            "evidence_status": "INCOMPLETE_OR_BLOCKED",
            "validation_and_holdout_accessed": False,
        })
        recorded += record_spec_experiment_outcome(
            strategy_id=row["strategy_id"], spec_sha256=spec["spec_sha256"],
            outcome=outcome, status="DEVELOPMENT_EXPLORATORY_COMPLETE",
            source="reports/futures/advanced_price_action/AUTONOMOUS_RESEARCH_SUMMARY.md",
            recorded_at=recorded_at,
        )
    return {"recorded": recorded}


if __name__ == "__main__":
    print(register_stage234())
