from pathlib import Path

import pandas as pd
import pytest

from src.backtest.tradingview_m2k_sizing_analysis import (
    NativeTrade,
    fixed_trade_cost_overlay,
    replay_topstep,
    validate_stress_export_independence,
    validate_trades,
)
from src.backtest.tradingview_m2k_sizing_spec import build_specs


def _trade(number, day, pnl, mae, quantity=1, risk=100.0):
    return NativeTrade(
        trade_number=number, direction="long",
        entry_time=pd.Timestamp(f"{day} 10:00"),
        exit_time=pd.Timestamp(f"{day} 11:00"),
        entry_price=2000.0, exit_price=2001.0,
        quantity=quantity, planned_risk_usd=risk,
        pnl_usd=pnl, commission_usd=1.22 * quantity,
        favorable_excursion_usd=max(0.0, pnl),
        adverse_excursion_usd=mae, exit_signal="LX",
    )


def test_fixed_trade_overlay_uses_actual_quantities_and_half_dollar_tick():
    records = [_trade(1, "2025-03-17", 10, -5, quantity=2),
               _trade(2, "2025-03-18", 10, -5, quantity=5)]
    one = fixed_trade_cost_overlay(records, 1)
    two = fixed_trade_cost_overlay(records, 2)
    assert one["mechanical_extra_cost_usd"] == 7.0
    assert two["mechanical_extra_cost_usd"] == 14.0


def test_adaptive_policy_rejects_risk_above_frozen_budget():
    spec = next(row for row in build_specs()
                if row["entry_family"] == "confirmed-breakout"
                and row["sizing_policy"] == "adaptive_planned_risk"
                and row["total_slippage_ticks_per_side"] == 1)
    valid = [_trade(1, "2025-03-17", 10, -5, quantity=2, risk=249.99)]
    invalid = [_trade(1, "2025-03-17", 10, -5, quantity=2, risk=250.01)]
    assert validate_trades(valid, spec)["passed"] is True
    assert validate_trades(invalid, spec)["checks"]["adaptive_risk_at_most_250"] is False


def test_topstep_floor_trails_eod_and_unrealized_breach_is_interval_only():
    records = [
        _trade(1, "2025-03-17", 1000, -100),
        _trade(2, "2025-03-18", -200, -2100),
    ]
    result = replay_topstep(records)
    assert result["daily_path"][0]["next_floor_usd"] == 49000.0
    assert result["survived_full_historical_path"] is False
    assert result["first_breach"]["exact_timestamp"] is None
    assert "entry_exit_interval" in result["first_breach"]["timestamp_precision"]


def test_topstep_completion_requires_objective_consistency_and_no_breach():
    records = [
        _trade(1, "2025-03-17", 1600, -50),
        _trade(2, "2025-03-18", 1400, -50),
    ]
    result = replay_topstep(records)
    assert result["terminal_profit_objective_met"] is True
    assert result["terminal_consistency_met"] is True
    assert result["combine_completed_before_disqualification"] is True


def test_all_present_native_exports_are_nonempty_and_expected(tmp_path):
    export_root = Path("reports/futures/tradingview_m2k_sizing/native_exports")
    present = list(export_root.glob("*.csv"))
    assert len(present) == 30
    assert all(path.stat().st_size > 0 for path in present)


def test_duplicate_native_export_across_stress_tiers_is_rejected():
    template = {
        "entry_family": "breakout-retest",
        "sizing_policy": "adaptive-250",
        "export_sha256": "same",
        "metrics": {"trades": 10},
    }
    results = {
        "slip2": {**template, "total_slippage_ticks_per_side": 2},
        "slip3": {**template, "total_slippage_ticks_per_side": 3},
    }
    with pytest.raises(RuntimeError, match="byte-identical"):
        validate_stress_export_independence(results)
