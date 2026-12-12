"""Fail-closed institutional research qualification controls.

Passing these gates means evidence is complete enough for the stated research
stage. It is never proof that future profitability exists.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np


def holm_bonferroni(p_values: Mapping[str, float], alpha: float = 0.05) -> dict[str, Any]:
    """Family-wise error correction with explicit trial-family accounting."""
    if not p_values:
        return {"alpha": alpha, "trials": 0, "results": {}, "any_rejected": False}
    ordered = sorted((float(value), str(name)) for name, value in p_values.items())
    stopped = False
    results: dict[str, Any] = {}
    total = len(ordered)
    for rank, (value, name) in enumerate(ordered, 1):
        threshold = alpha / (total - rank + 1)
        rejected = not stopped and value <= threshold
        if not rejected:
            stopped = True
        results[name] = {"p_value": value, "holm_threshold": threshold, "rejected": rejected}
    return {"alpha": alpha, "trials": total, "results": results,
            "any_rejected": any(row["rejected"] for row in results.values())}


def tail_risk_stress(net_r: Sequence[float], block_size: int = 5) -> dict[str, Any]:
    """Describe loss concentration without assuming normally distributed returns."""
    values = np.asarray(list(net_r), dtype=float)
    if not len(values):
        return {"observations": 0, "worst_trade_r": None, "expected_shortfall_10pct_r": None,
                "worst_block_r": None, "max_consecutive_losses": 0}
    tail_count = max(1, math.ceil(len(values) * .10))
    sorted_values = np.sort(values)
    width = min(max(1, block_size), len(values))
    blocks = np.convolve(values, np.ones(width), mode="valid")
    run = worst_run = 0
    for value in values:
        run = run + 1 if value < 0 else 0
        worst_run = max(worst_run, run)
    return {"observations": len(values), "worst_trade_r": float(values.min()),
            "expected_shortfall_10pct_r": float(sorted_values[:tail_count].mean()),
            "worst_block_size": width, "worst_block_r": float(blocks.min()),
            "max_consecutive_losses": worst_run,
            "note": "Descriptive historical stress; not a parametric tail forecast."}


def break_even_extra_cost(net_pnl_usd: Sequence[float]) -> dict[str, Any]:
    values = np.asarray(list(net_pnl_usd), dtype=float)
    return {"observations": len(values),
            "break_even_extra_cost_per_trade_usd": float(values.sum() / len(values)) if len(values) else None,
            "note": "Uniform additional round-trip cost that reduces sample net P&L to zero."}


def evaluate_four_gates(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate research, statistical, economic and operational validity.

    Each requirement declares whether a failure is missing functionality or
    insufficient observations. Unknown/missing values fail closed.
    """
    definitions = {
        "research": {
            "economic_hypothesis_documented": "functionality",
            "rules_frozen_and_hashed": "functionality",
            "admitted_data_and_lineage": "functionality",
            "trial_family_registered": "functionality",
        },
        "statistical": {
            "chronological_oos_design": "functionality",
            "multiple_testing_control": "functionality",
            "walk_forward_stability": "observations",
            "uncertainty_excludes_no_edge": "observations",
            "independent_temporal_evidence": "observations",
        },
        "economic": {
            "net_of_realistic_costs": "functionality",
            "positive_under_preregistered_cost_stress": "observations",
            "drawdown_and_tail_within_risk_budget": "observations",
            "edge_has_execution_capacity_margin": "observations",
        },
        "operational": {
            "independent_replay_exact": "functionality",
            "append_only_monitoring": "functionality",
            "data_failure_controls": "functionality",
            "broker_execution_disabled": "functionality",
            "human_release_authority": "functionality",
        },
    }
    gates, blockers = {}, []
    for gate, requirements in definitions.items():
        checks = {}
        for name, category in requirements.items():
            passed = evidence.get(name) is True
            checks[name] = {"passed": passed, "blocker_type": None if passed else category}
            if not passed:
                blockers.append({"gate": gate, "requirement": name, "type": category})
        gates[gate] = {"passed": all(row["passed"] for row in checks.values()), "checks": checks}
    return {"protocol_version": "strategy_qualification_v1", "qualified": not blockers,
            "interpretation": "Evidence-completeness gate, not proof of future profitability.",
            "gates": gates, "blockers": blockers}


def registry_gate_evidence() -> dict[str, bool]:
    """Bind qualification trial controls to the append-only registry."""
    from src.research.experiment_registry import registry_multiple_testing

    status = registry_multiple_testing()
    return {"trial_family_registered": status["registered_trials"] > 0,
            "multiple_testing_control": status["qualification_ready"]}
