"""Reproducible report and frozen confirmation protocol for the bounded experiment."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

from src.backtest.strategy_qualification_protocol import evaluate_four_gates
from src.research.experiment_registry import read_registry


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/futures/indicator_filter_experiment"
CONFIRMATION_FROZEN_AT = "2026-10-25T21:05:31Z"
CONFIG_LABELS = {
    "A_original": "A Original",
    "B_elevated_rvol": "B RVOL>=1.5",
    "C_directional_sma20": "C Directional SMA20",
    "D_directional_session_vwap": "D Directional VWAP",
    "E_elevated_rvol_and_sma20": "E RVOL>=1.5 + SMA20",
}
SCENARIO_LABELS = {"base": "Base", "plus_1_tick_per_side": "+1 tick/side",
                   "plus_2_ticks_per_side": "+2 ticks/side"}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _session_values(table: pd.DataFrame, configuration: str, scenario: str) -> np.ndarray:
    selected = table[(table.configuration == configuration) &
                     (table.scenario == scenario) &
                     (table.eligible_session.astype(bool))].sort_values("session")
    return selected.net_pnl_usd.to_numpy(dtype=float)


def _hac_effective_sd(values: np.ndarray, lag: int = 13) -> dict[str, float]:
    centered = values - values.mean()
    variance = float(np.dot(centered, centered) / len(centered)) if len(centered) else 0.0
    inflation = 1.0
    if variance > 0:
        for offset in range(1, min(lag, len(centered) - 1) + 1):
            rho = float(np.dot(centered[offset:], centered[:-offset]) / (len(centered) * variance))
            inflation += 2.0 * (1.0 - offset / (lag + 1.0)) * rho
    inflation = max(1.0, inflation)
    raw_sd = float(np.std(values, ddof=1))
    return {"raw_session_sd_usd": raw_sd, "bartlett_lag": lag,
            "variance_inflation_floor_1": inflation,
            "planning_effective_sd_usd": raw_sd * math.sqrt(inflation)}


def _required_sessions(sd: float, null: float, alternatives: list[float]) -> list[dict[str, Any]]:
    # Conservative per-claim planning alpha for a two-claim Holm family.
    z_alpha = NormalDist().inv_cdf(1.0 - 0.025)
    z_power = NormalDist().inv_cdf(0.80)
    rows = []
    for alternative in alternatives:
        margin = alternative - null
        rows.append({"null_benchmark_usd_per_session": null,
                     "planning_alternative_usd_per_session": alternative,
                     "margin_above_null_usd_per_session": margin,
                     "required_eligible_sessions_approx": math.ceil(((z_alpha + z_power) * sd / margin) ** 2)})
    return rows


def _confirmation_protocol(results: dict[str, Any], sessions: pd.DataFrame) -> dict[str, Any]:
    scenario = "plus_2_ticks_per_side"
    baseline = _session_values(sessions, "A_original", scenario)
    candidate = _session_values(sessions, "B_elevated_rvol", scenario)
    paired = candidate - baseline
    paired_sd = _hac_effective_sd(paired)
    standalone_sd = _hac_effective_sd(candidate)
    return {
        "schema_version": "nq_or_continuation_confirmation_protocol_v1",
        "frozen_at_utc": CONFIRMATION_FROZEN_AT,
        "status": "FROZEN_NOT_RUN_DEFERRED_NO_ROBUST_DEVELOPMENT_IMPROVEMENT",
        "candidate": "B_elevated_rvol",
        "control": "A_original",
        "justification": "B is the simplest pre-existing research lead; E produced the same trades, D was redundant, and C worsened development economics. This selection does not claim B passed development.",
        "strategy_sha256": json.loads((OUT / "frozen_plan.json").read_text())["base_strategy_sha256"],
        "configuration_definition": "Original NQ opening-range continuation plus fixed relative volume >= 1.5.",
        "data": {
            "source": "Massive exact-contract NQ 1-minute bars collected after protocol freeze",
            "first_possible_completed_session": "2026-10-26",
            "session": "09:30-16:00 America/New_York, admitted complete RTH sessions only",
            "exclusions": ["roll sessions", "shortened or incomplete sessions", "provider/data-quality failures"],
            "warmup": "20 prior admitted non-roll same-contract observations for each 5-minute clock slot; calculation-required and never initialized from historical validation/holdout",
            "historical_validation": "SEALED_NOT_EVALUATED",
            "historical_holdout": "SEALED_NOT_EVALUATED",
        },
        "primary_cost_scenario": "+2 adverse ticks per side beyond base, $5 round-turn commission",
        "primary_endpoints": [
            {"claim_id": "incremental_economic_improvement",
             "measure": "paired B-minus-A net USD per identical eligible session",
             "null": "mean <= $5 per eligible session",
             "minimum_economically_worthwhile_improvement": "$5 per eligible session (planning assumption: one NQ tick; not an approved deployment threshold)"},
            {"claim_id": "standalone_net_profitability",
             "measure": "B net USD per eligible session",
             "null": "mean <= $0 per eligible session",
             "minimum_economically_worthwhile_improvement": "positive after the primary stressed-cost model"},
        ],
        "descriptive_sensitivities": ["base costs", "+1 adverse tick per side"],
        "inference": {
            "method": "one-sided centered circular moving-block bootstrap on session outcomes",
            "block_rule": "floor(sqrt(number of eligible sessions)), minimum 2",
            "resamples": 10000, "seed": 20261025,
            "family": "two claims above for one candidate/control pair",
            "family_wise_alpha": 0.05, "correction": "Holm-Bonferroni using valid bootstrap p-values",
            "no_interim_testing": True,
        },
        "planning_variability": {
            "source": "development plus-two-tick scenario; variability only, not assumed future edge",
            "paired_increment": paired_sd, "standalone_candidate": standalone_sd,
            "paired_sensitivity": _required_sessions(paired_sd["planning_effective_sd_usd"], 5.0, [10.0, 15.0, 25.0]),
            "standalone_sensitivity": _required_sessions(standalone_sd["planning_effective_sd_usd"], 0.0, [5.0, 10.0, 20.0]),
            "warning": "Normal-approximation planning sensitivities; the bootstrap remains the specified analysis. Development winner returns are not used as assumed effects.",
        },
        "fixed_endpoint": {
            "eligible_sessions": 700,
            "rationale": "Approximately supports 80% planning power only for large effects: about $25/session incremental versus the $5 threshold and about $20/session standalone. Smaller effects require the larger sensitivity-table samples.",
            "calendar_deadline": None,
            "insufficient_at_endpoint": "INCONCLUSIVE; do not relax admission, add historical validation/holdout, or restart the error budget",
        },
        "outcomes": {
            "success": "Both Holm-adjusted claims reject their stated nulls; primary stressed economics are positive; exact independent replay and all operational/data gates pass.",
            "failure": "Either primary point estimate is at or below its null, or a material data/replay/operational gate fails.",
            "inconclusive": "Otherwise, including insufficient admitted sessions or intervals crossing a null.",
        },
        "broker_execution_enabled": False,
    }


def _format(value: Any, digits: int = 2) -> str:
    if value is None:
        return "NA"
    return f"{float(value):.{digits}f}"


def build_report() -> dict[str, Any]:
    results = json.loads((OUT / "results.json").read_text(encoding="utf-8"))
    verification = json.loads((OUT / "reference_verification.json").read_text(encoding="utf-8"))
    if verification["status"] != "EXACT_MATCH":
        raise RuntimeError("independent verification mismatch; report generation blocked")
    sessions = pd.read_csv(OUT / "sessions.csv")
    old = json.loads((ROOT / "reports/futures/exploratory_next_generation/development_report.json").read_text())
    old_base = old["results"]["explore-opening-range-continuation-v1"]["products"]["NQ"]["baseline"]
    new_base = results["cells"]["A_original|base"]
    baseline_fields = ("trades", "win_rate", "expectancy_r", "profit_factor", "max_drawdown_usd", "net_pnl_usd")
    baseline_reconciled = all(old_base[field] == new_base[field] for field in baseline_fields)
    if not baseline_reconciled:
        raise RuntimeError("unchanged baseline did not reproduce")

    protocol = _confirmation_protocol(results, sessions)
    (OUT / "confirmation_protocol.json").write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")

    gate_evidence = {
        "economic_hypothesis_documented": True, "rules_frozen_and_hashed": True,
        "admitted_data_and_lineage": True, "trial_family_registered": True,
        "chronological_oos_design": True, "multiple_testing_control": True,
        "walk_forward_stability": False, "uncertainty_excludes_no_edge": False,
        "independent_temporal_evidence": False, "net_of_realistic_costs": True,
        "positive_under_preregistered_cost_stress": False,
        "drawdown_and_tail_within_risk_budget": False,
        "edge_has_execution_capacity_margin": False, "independent_replay_exact": True,
        "append_only_monitoring": True, "data_failure_controls": True,
        "broker_execution_disabled": True, "human_release_authority": True,
    }
    gates = evaluate_four_gates(gate_evidence)
    (OUT / "qualification_gates.json").write_text(json.dumps(gates, indent=2) + "\n", encoding="utf-8")

    registry = read_registry()
    registrations = [row for row in registry if row.get("event_type") == "experiment_registration"]
    trial_accounting = {
        "registry_events": len(registry), "registration_records": len(registrations),
        "partially_reconstructed_records": sum(row.get("historical_status") == "PARTIALLY_RECONSTRUCTED" for row in registrations),
        "monitoring_registrations": sum(row.get("dataset_partition") == "prospective_post_2026-10-23" for row in registrations),
        "current_family": {"control_reruns": 1, "hypothesis_configuration_searches": 4,
                           "cost_sensitivities": 3, "independent_replications": 0},
        "lifetime_statistical_hypothesis_count": "UNKNOWN_INCOMPLETE_LEGACY_METADATA",
    }

    table = []
    for scenario in SCENARIO_LABELS:
        for configuration in CONFIG_LABELS:
            cell = results["cells"][f"{configuration}|{scenario}"]
            table.append({"configuration": CONFIG_LABELS[configuration], "scenario": SCENARIO_LABELS[scenario],
                          **cell})

    lines = [
        "# Controlled NQ Indicator-Filter Experiment",
        "",
        f"Classification: **{results['classification']}**. Validation and holdout: **sealed, not evaluated**. ",
        f"Frozen plan: `{results['plan_sha256']}`. Development: {results['date_range'][0]} through {results['date_range'][1]}, "
        f"{results['admitted_development_sessions']} identical eligible sessions per cell.",
        "",
        "## Results",
        "",
        "| Configuration | Costs | Trades | Accepted / rejected | Net $ | $ / eligible session | Paired Δ $/session | 95% exploratory block CI | Exp. R | Win % | Avg win/loss R | PF | Max DD $ | Worst $ | Top-profit concentration |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in table:
        ci = row["paired_uncertainty"]["ci95"]
        ci_text = "NA" if ci is None else f"[{_format(ci[0])}, {_format(ci[1])}]"
        lines.append(
            f"| {row['configuration']} | {row['scenario']} | {row['trades']} | {row['accepted_setups']} / {row['rejected_setups']} | "
            f"{_format(row['net_pnl_usd'])} | {_format(row['net_pnl_per_eligible_session'])} | "
            f"{_format(row['paired_improvement_usd_per_session'])} | {ci_text} | {_format(row['expectancy_r'], 4)} | "
            f"{_format(100 * row['win_rate'] if row['win_rate'] is not None else None, 1)} | "
            f"{_format(row['average_win_r'], 3)} / {_format(row['average_loss_r'], 3)} | "
            f"{_format(row['profit_factor'], 3)} | {_format(row['max_drawdown_usd'])} | "
            f"{_format(row['worst_trade_usd'])} | {_format(100 * row['largest_trade_profit_concentration'], 1)}% |"
        )
    lines.extend([
        "",
        "Max drawdown is peak-to-trough cumulative costed trade P&L from a zero baseline. One trade is allowed per session, so worst trade equals worst session and trade/session profit concentration coincide. No completed trade had a same-minute stop/target ambiguity.",
        "",
        "## Finding",
        "",
        "- A reproduced the frozen baseline exactly: 20 trades, $1,965 net, 0.1685 R/trade, and $1,820 max drawdown.",
        "- B and E improved base-cost net by only $155 total ($0.79/session), but were worse than A under both stressed paths (-$1.49 and -$1.23/session). Their eight trades are sparse; block intervals span material losses and gains. E did not change the executed trades relative to B.",
        "- C worsened all paired comparisons and changed the chronological path (21 base-cost trades versus 20), demonstrating why ledger filtering is not equivalent to replay.",
        "- D was exactly identical to A: on these opening-range breakout bars, the directional VWAP condition rejected nothing and provides no incremental testable behavior.",
        "- Stress P&L is non-monotonic because the frozen strategy recomputes target and initial-risk eligibility from the adversely slipped entry; an extra tick can change both target distance and risk-cap admission. This is a documented execution-model limitation, not evidence that worse fills help live trading.",
        "- Result: no filtered variant shows robust economic improvement. B/E are inconclusive at base and fail robustness; C worsened; D is redundant. None qualifies.",
        "",
        "## Data and decision integrity",
        "",
        "The 199 admitted development sessions contained exact contracts NQH5, NQM5, NQU5, NQZ5, and NQH6. Four causal transition dates (2025-03-19, 2025-06-17, 2025-09-16, and 2025-12-16) were excluded as roll sessions, leaving 195 identical eligible sessions. All were admitted regular 390-minute RTH sessions; unavailable, shortened, duplicate, stale, or invalid sessions were excluded rather than scored as zero-return sessions.",
        "",
        "Provider timestamps are UTC one-minute bar starts. Research bars are aligned to America/New_York five-minute starts and become usable only at `start + 5 minutes`; RTH uses starts 09:30 through 15:59 on the local trade date. VWAP is causal cumulative HLC3×volume/volume reset at 09:30. RVOL uses the current completed five-minute volume divided by the prior 20 admitted non-roll same-contract observations at the identical clock start, excluding the current bar. SMA20 uses the latest 20 completed five-minute closes within the same contract. Contract transitions reset both histories. The 20-session RVOL warm-up is calculation-required, not an added discretionary restriction; no sealed data initialize it.",
        "",
        "## Stability and sufficiency",
        "",
        "Five subperiods were fixed before outcomes: 39 eligible sessions each. Full per-cell subperiod and existing-regime metrics are in `results.json`. Under base costs B/E had trade counts 0, 4, 3, 1, 0; A had 3, 5, 7, 3, 2. This is too sparse for stable subgroup inference.",
        "",
        "The paired bootstrap used 195 sessions, circular blocks of 13, seed 20261025, and 10,000 resamples. Resamples are computational draws, not observations. The development data do not supply independent temporal confirmation, and legacy registry metadata do not establish a complete lifetime hypothesis count.",
        "",
        "## Verification and evidence",
        "",
        f"Independent reference replay: **{verification['status']}** across {verification['reference_sessions']} cell-sessions and {verification['reference_trades']} trades; false negatives {verification['false_negatives']}, false positives {verification['false_positives']}, timestamp mismatches {verification['timestamp_mismatches']}, execution mismatches {verification['execution_mismatches']}.",
        "",
        "TradingView parity remains unverified and is not claimed; all comparisons use independently reproducible local formulas on admitted bars. The stale RSI-divergence attribution was not used.",
        "",
        "## Qualification and next evidence",
        "",
        "Research and operational gates pass for this bounded exploratory record. Statistical and economic gates fail: there is no independent temporal evidence, paired uncertainty includes the relevant null, cost-stress improvement is absent, and sample/tail evidence is limited. Overall qualification therefore fails; broker execution remains disabled.",
        "",
        "The separate `confirmation_protocol.json` freezes B versus A only, under the +2-tick stress, with two Holm-controlled claims at 5% family-wise error. Its 700-session endpoint is powered only for large effects; sensitivity estimates show smaller economically relevant effects need thousands of eligible sessions. The protocol is frozen but deferred because development did not show robust improvement.",
        "",
        "## Reproduction",
        "",
        "```bash",
        ".venv/bin/python -m src.backtest.indicator_filter_experiment --register-only",
        ".venv/bin/python -m src.backtest.indicator_filter_experiment",
        ".venv/bin/python -m src.backtest.indicator_filter_experiment_reference",
        ".venv/bin/python -m src.backtest.indicator_filter_report",
        ".venv/bin/python -m pytest tests/test_indicator_filter_experiment.py tests/test_experiment_registry.py tests/test_strategy_qualification_protocol.py -q",
        "```",
    ])
    (OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    artifacts = ["frozen_plan.json", "results.json", "trades.csv", "sessions.csv",
                 "reference_trades.csv", "reference_verification.json",
                 "confirmation_protocol.json", "qualification_gates.json", "REPORT.md"]
    checksums = {name: _sha256(OUT / name) for name in artifacts}
    receipt = {"schema_version": "indicator_filter_experiment_receipt_v1",
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "baseline_reconciled": baseline_reconciled, "trial_accounting": trial_accounting,
               "artifact_sha256": checksums, "broker_execution_enabled": False}
    (OUT / "artifact_checksums.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return {"report": str((OUT / "REPORT.md").relative_to(ROOT)),
            "confirmation_protocol": str((OUT / "confirmation_protocol.json").relative_to(ROOT)),
            "baseline_reconciled": baseline_reconciled, "reference_status": verification["status"],
            "qualified": gates["qualified"], "trial_accounting": trial_accounting}


if __name__ == "__main__":
    print(json.dumps(build_report(), indent=2))
