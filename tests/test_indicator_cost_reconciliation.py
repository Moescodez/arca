import pandas as pd
import pytest

from src.backtest import indicator_cost_reconciliation as icr


@pytest.fixture(autouse=True)
def _outputs_in_a_temporary_folder(tmp_path, monkeypatch):
    """reconcile() writes reconciliation_v1/ (CSV, JSON, report, checksums); until 2026-11-12 this test rewrote the live evidence file on every run (restored from backup; see reports/research/test_pollution_2026-11-12)."""
    monkeypatch.setattr(icr, "OUT", tmp_path / "reconciliation_v1")

from src.backtest.indicator_cost_reconciliation import (
    OUT, TICK_VALUE, mechanical_extra_cost, reconcile,
)


def test_independent_nq_tick_cost_arithmetic():
    assert TICK_VALUE == 5.0
    assert mechanical_extra_cost(8, 1, 1) == 80.0
    assert mechanical_extra_cost(8, 2, 1) == 160.0


def test_reconciliation_matches_trade_sets_costs_and_session_accounting():
    result = reconcile()
    assert result["current_experiment_implementation_defect"] is False
    assert result["performance_or_planning_inputs_changed"] is False
    assert result["contract_arithmetic"]["independent_pnl_mismatches"] == 0
    assert result["b_e_cost_aggregate"][0]["fixed_trade_diagnostic_net_pnl_usd"] == 2040.0
    assert result["b_e_cost_aggregate"][0]["rule_driven_target_exit_adjustment_usd"] == 60.0
    assert result["b_e_cost_aggregate"][1]["fixed_trade_diagnostic_net_pnl_usd"] == 1960.0
    assert result["b_e_cost_aggregate"][1]["rule_driven_target_exit_adjustment_usd"] == 120.0
    assert all(row["trade_for_trade_exact"] for row in result["trade_sets"]["exact_equivalence"])
    assert result["session_accounting"]["verified_records"] == 2985
    assert result["session_accounting"]["excluded_net_values_nonnull"] == 0

    detail = pd.read_csv(icr.OUT / "b_e_per_trade_cost_reconciliation.csv")
    assert len(detail) == 8
    assert set(detail.quantity) == {1}
    assert set(detail.target_move_favorable_points_plus_1) == {0.75}
