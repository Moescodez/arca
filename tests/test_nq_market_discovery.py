from __future__ import annotations

import json

import pandas as pd

from src.research.experiment_registry import read_registry
from src.research.nq_market_discovery import (
    DEVELOPMENT_END,
    OUTPUT_ROOT,
    _detailed_outcome,
    build_nq_cycle2_spec,
)


def test_detailed_outcome_retains_excursions_and_ambiguity() -> None:
    frame = pd.DataFrame({
        "session_end_date": ["2026-01-02"] * 3,
        "selected_contract": ["NQH6"] * 3,
        "close": [100.0, 100.2, 100.1], "high": [100.1, 101.2, 100.4],
        "low": [99.9, 98.8, 99.7], "atr14": [1.0] * 3,
    })
    result = _detailed_outcome(frame, 0, "BULLISH", 2)
    assert result["state"] == "AMBIGUOUS"
    assert result["time_to_continuation_bars"] == 1
    assert result["time_to_reversal_bars"] == 1
    assert result["mfe_atr"] == 1.2
    assert result["mae_atr"] == 1.2

    one_sided = frame.assign(high=[100.1, 99.9, 99.8], low=[99.9, 99.7, 99.6])
    result = _detailed_outcome(one_sided, 0, "BULLISH", 2)
    assert result["mfe_atr"] == 0.0
    assert result["mae_atr"] >= 0.0


def test_cycle2_spec_is_deterministic_and_sealed() -> None:
    left, right = build_nq_cycle2_spec(), build_nq_cycle2_spec()
    assert left["spec_sha256"] == right["spec_sha256"]
    assert left["development_end_inclusive"] == DEVELOPMENT_END
    assert left["validation_and_holdout_accessed"] is False
    assert left["physical_csv_prefix_rows"] == 282_939
    assert "causal volatility regime" in " ".join(left["matching"])


def test_generated_nq_cycle_is_bounded_auditable_and_complete() -> None:
    result = json.loads((OUTPUT_ROOT / "summary.json").read_text(encoding="utf-8"))
    assert result["admission"]["development_sessions_admitted"] == 199
    assert result["admission"]["development_last"] == DEVELOPMENT_END
    assert result["validation_and_holdout_accessed"] is False
    assert result["broker_execution_enabled"] is False
    assert result["new_backtest_opened"] is False
    assert result["mnq_feasibility_run"] is False
    assert result["nq_risk_diagnostic"]["eligible_signals"] == 187
    assert result["nq_risk_diagnostic"]["risk_cap_rejections"] == 187
    assert result["nq_risk_diagnostic"]["minimum_modeled_risk_usd"] == 855
    cash = result["pattern_audit"]["cash_calendar"]
    assert cash["opening_range_non_roll_eligible_sessions"] == 195
    assert len(cash["roll_sessions_excluded_from_opening_range_events"]) == 4

    events = pd.read_csv(OUTPUT_ROOT / "corrected_pattern_events.csv")
    assert events.session.max() <= DEVELOPMENT_END
    assert events.control_session.dropna().max() <= DEVELOPMENT_END
    assert {"mfe_atr", "mae_atr", "time_to_continuation_bars",
            "time_to_reversal_bars", "volume_state", "relative_volume",
            "higher_timeframe_state", "higher_timeframe_aligned"}.issubset(events.columns)
    comparisons = pd.read_csv(OUTPUT_ROOT / "corrected_pattern_comparisons.csv")
    assert comparisons.exact_match_balance_verified.all()
    assert (comparisons.complete_pairs <= comparisons.candidate_event_rows).all()
    assert comparisons.cluster_bootstrap_ci95.notna().any()
    cross = pd.read_csv(OUTPUT_ROOT / "cross_market_comparison.csv")
    pattern_cross = cross.loc[cross.comparison_type == "matched_pattern_effect"]
    assert {"cluster_bootstrap_ci95_nq", "cluster_bootstrap_ci95_rty",
            "directional_consistency", "candidate_event_rows_nq", "complete_pairs",
            "candidate_event_rows_rty", "event_count"}.issubset(pattern_cross.columns)
    assert set(pattern_cross.directional_consistency).issubset({
        "SAME_DIRECTION", "OPPOSITE_DIRECTION", "INCONCLUSIVE_UNCERTAINTY",
    })
    assert (OUTPUT_ROOT / "nq_evidence_profile.png").stat().st_size > 10_000

    ids = set(result["registry_strategy_ids"].values())
    registry = [row for row in read_registry() if row.get("strategy_id") in ids]
    assert len([row for row in registry if row["event_type"] == "experiment_registration"]) == 4
    assert len([row for row in registry if row["event_type"] == "experiment_outcome"]) >= 4
    assert len([row for row in registry
                if row["event_type"] == "experiment_outcome_correction"]) >= 3
