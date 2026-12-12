from pathlib import Path

from src.backtest.tradingview_m2k_sizing_spec import build_specs


def test_sizing_grid_is_exactly_two_by_five_by_three() -> None:
    specs = build_specs()
    assert len(specs) == 30
    assert {row["entry_family"] for row in specs} == {
        "confirmed-breakout", "breakout-retest"
    }
    assert {row["sizing_policy"] for row in specs} == {
        "fixed_quantity", "adaptive_planned_risk"
    }
    assert {row["total_slippage_ticks_per_side"] for row in specs} == {1, 2, 3}
    assert all(row["validation_and_holdout_accessed"] is False for row in specs)
    assert all(len(row["performance_periods"]) == 3 for row in specs)


def test_adaptive_rule_is_frozen_at_250_and_ten_contract_cap() -> None:
    adaptive = [row for row in build_specs() if row["sizing_policy"] == "adaptive_planned_risk"]
    assert len(adaptive) == 6
    assert all(row["adaptive_planned_risk_usd"] == 250.0 for row in adaptive)
    assert all(row["adaptive_quantity_range"] == [1, 10] for row in adaptive)


def test_pine_contains_causal_sizing_and_preserved_session_rules() -> None:
    pine = Path("tradingview/pine/thesisforge_m2k_sizing_v1.pine").read_text()
    assert '"Adaptive $250 risk"' in pine
    assert "math.floor(adaptiveRiskBudget / modeledPerContract)" in pine
    assert "qty=quantity" in pine
    assert "strategy.position_avg_price + 3.0 * riskPoints" in pine
    assert "excludedCashHoliday" in pine
    assert "forceExitOrderBar" in pine
    assert "f_plan(float estimatedEntry, float stopPrice)" in pine
    assert "f_submit" not in pine
