from pathlib import Path
import json

from src.backtest.tradingview_orb15_spec import build_specs


def test_first_batch_is_exactly_36_unique_frozen_trials():
    specs = build_specs()
    assert len(specs) == 36
    assert len({row["strategy_id"] for row in specs}) == 36
    assert len({row["spec_sha256"] for row in specs}) == 36
    assert {row["entry_timeframe_minutes"] for row in specs} == {1, 5}
    assert {row["entry_family"] for row in specs} == {
        "confirmed-breakout", "breakout-retest", "orb-fvg"
    }
    assert {row["target_r"] for row in specs} == {2, 3}


def test_every_trial_is_development_only_and_broker_disabled():
    for spec in build_specs():
        assert spec["development_dates"] == ["2025-03-17", "2026-01-02"]
        assert len(spec["excluded_roll_sessions"]) == 4
        assert len(spec["excluded_early_close_sessions"]) == 4
        assert spec["broker_execution_enabled"] is False
        assert spec["research_only"] is True


def test_pine_has_causal_and_risk_guards():
    pine = Path("tradingview/pine/thesisforge_orb15_futures_v1.pine").read_text()
    for text in (
        "barstate.isconfirmed", "process_orders_on_close=false", "use_bar_magnifier=true",
        "margin_long=5", "margin_short=5",
        "Slippage ticks per side (match Properties)",
        "Maximum initial risk (USD)", "time_close > breakoutConfirmedAt + 30",
        "fvgExpiresAt := time_close + 15", "strategy.cancel_all()",
    ):
        assert text in pine


def test_favorite_indicator_followup_is_bounded_and_non_executing():
    plan = json.loads(Path("reports/futures/tradingview_orb15/favorite_indicator_plan.json").read_text())
    assert plan["multiple_testing_family_size"] == 5
    assert len(plan["indicators"]) == 5
    assert plan["broker_execution_enabled"] is False
    assert plan["validation_and_holdout_sealed"] is True
    assert plan["separate_non_indicator_favorite"]["included_in_five"] is False

