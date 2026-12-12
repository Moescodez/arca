from __future__ import annotations

from pathlib import Path

from src.backtest.tradingview_orb15_analysis import (
    TradeRecord,
    analyze,
    fixed_trade_cost_overlay,
    replay_topstep_mll,
    rescale_to_micro,
)


def test_matrix_is_complete_and_native_ledgers_reconcile() -> None:
    result = analyze()

    assert result["matrix_cells"] == 36
    assert result["completed_cells"] == 36
    assert result["native_trade_exports"] == 27
    assert result["independent_ledger_verification"]["status"] == "verified"
    assert result["stress_ledger_verification"]["status"] == "verified"


def test_fixed_trade_overlay_uses_two_sides_and_outright_tick_value() -> None:
    overlay = fixed_trade_cost_overlay(5_000.0, 44, "RTY", 1)

    assert overlay["mechanical_extra_cost_usd"] == 440.0
    assert overlay["overlaid_net_pnl_usd"] == 4_560.0


def test_topstep_floor_trails_end_of_day_and_never_moves_down() -> None:
    records = [
        TradeRecord(1, PathTimestamp("2025-01-02 10:00"), PathTimestamp("2025-01-02 11:00"), 500, -100, 5),
        TradeRecord(2, PathTimestamp("2025-01-03 10:00"), PathTimestamp("2025-01-03 11:00"), -250, -300, 5),
    ]
    replay = replay_topstep_mll(records)

    assert replay["daily_path"][0]["next_session_floor_usd"] == 48_500.0
    assert replay["daily_path"][1]["next_session_floor_usd"] == 48_500.0
    assert not replay["breached"]


def test_micro_rescaling_replaces_mini_commission() -> None:
    record = TradeRecord(
        1,
        PathTimestamp("2025-01-02 10:00"),
        PathTimestamp("2025-01-02 11:00"),
        995.0,
        -102.5,
        5.0,
    )
    micro = rescale_to_micro([record], 1)[0]

    assert round(micro.pnl_usd, 2) == 98.78
    assert round(micro.adverse_excursion_usd, 2) == -10.61


def PathTimestamp(value: str):
    import pandas as pd

    return pd.Timestamp(value)
