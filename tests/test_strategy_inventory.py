from src.backtest.strategy_inventory import build_strategy_inventory


def test_inventory_is_deterministic_and_fails_closed():
    first = build_strategy_inventory()
    second = build_strategy_inventory()
    assert first == second
    assert first["selection_decision"] == "NO_STRATEGY_QUALIFIES"
    assert first["qualifying_strategies"] == []


def test_inventory_distinguishes_backtests_from_signal_prototypes():
    rows = {row["id"]: row for row in build_strategy_inventory()["strategies"]}
    assert rows["legacy-a-plus-portfolio"]["implementation_status"] == "implemented_backtest"
    assert rows["pattern-policy"]["independently_testable"] is True
    assert rows["orb-fvg"]["implementation_status"] == "signal_prototype_not_backtest_ready"
    assert rows["orb-fvg"]["independently_testable"] is False
