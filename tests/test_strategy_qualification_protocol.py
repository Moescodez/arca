from src.backtest.strategy_qualification_protocol import (
    break_even_extra_cost,
    evaluate_four_gates,
    holm_bonferroni,
    tail_risk_stress,
)


def test_holm_stops_after_first_non_rejection():
    result = holm_bonferroni({"a": .01, "b": .03, "c": .04}, alpha=.05)
    assert result["results"]["a"]["rejected"] is True
    assert result["results"]["b"]["rejected"] is False
    assert result["results"]["c"]["rejected"] is False


def test_tail_stress_preserves_order_and_reports_loss_cluster():
    result = tail_risk_stress([1, -1, -1, -1, 2], block_size=3)
    assert result["max_consecutive_losses"] == 3
    assert result["worst_block_r"] == -3
    assert result["expected_shortfall_10pct_r"] == -1


def test_break_even_cost_uses_net_costed_pnl():
    assert break_even_extra_cost([100, -40, 30])["break_even_extra_cost_per_trade_usd"] == 30


def test_gates_distinguish_controls_from_observation_shortfalls():
    result = evaluate_four_gates({"rules_frozen_and_hashed": True, "broker_execution_disabled": True})
    assert result["qualified"] is False
    kinds = {row["type"] for row in result["blockers"]}
    assert kinds == {"functionality", "observations"}
