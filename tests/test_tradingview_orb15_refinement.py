from __future__ import annotations

from pathlib import Path

from src.backtest.tradingview_orb15_spec_v1_3 import (
    CASH_CLOSED_SESSIONS,
    build_indicator_specs,
    build_mini_stress_specs,
    build_micro_specs,
    build_micro_stress_specs,
    build_specs,
)


def test_cash_holidays_and_refinement_families_are_frozen() -> None:
    assert "2025-05-26" in CASH_CLOSED_SESSIONS
    assert "2025-06-19" in CASH_CLOSED_SESSIONS
    assert "2025-09-01" in CASH_CLOSED_SESSIONS
    assert "2025-11-27" in CASH_CLOSED_SESSIONS
    assert len(build_specs()) == 36
    assert len(build_micro_specs()) == 12
    assert len(build_micro_stress_specs()) == 2
    assert len(build_mini_stress_specs()) == 4
    assert len(build_indicator_specs()) == 8


def test_micro_specs_use_native_symbols_quantities_and_fees() -> None:
    specs = build_micro_specs()
    assert {row["symbol"] for row in specs} == {
        "CME_MINI:M2K1!", "CME_MINI:MNQ1!", "CME_MINI:MES1!"
    }
    assert {row["contracts"] for row in specs} == {1, 2, 5, 10}
    assert {row["round_turn_cost_usd_per_contract"] for row in specs} == {1.22}


def test_m2k_stress_specs_are_full_native_replays() -> None:
    specs = build_micro_stress_specs()
    assert [row["total_slippage_ticks_per_order"] for row in specs] == [2, 3]
    assert all(row["symbol"] == "CME_MINI:M2K1!" for row in specs)
    assert all(row["contracts"] == 10 for row in specs)
    assert all(row["stress_kind"] == "full_native_strategy_replay" for row in specs)


def test_rty_stress_specs_cover_only_the_two_existing_leaders() -> None:
    specs = build_mini_stress_specs()
    assert {
        (row["entry_timeframe_minutes"], row["entry_family"])
        for row in specs
    } == {(1, "confirmed-breakout"), (5, "breakout-retest")}
    assert {row["total_slippage_ticks_per_order"] for row in specs} == {2, 3}


def test_pine_multiplies_risk_by_quantity_and_excludes_cash_holidays() -> None:
    pine = Path("tradingview/pine/thesisforge_orb15_futures_v1_3.pine").read_text()
    assert "float modeled = modeledPerContract * contracts" in pine
    assert "excludedCashHoliday" in pine
    assert "qty=contracts" in pine
    assert '"EMA cloud trend"' in pine
    assert "float ema8 = ta.ema(hl2, 8)" in pine
    assert "float ema50 = ta.ema(hl2, 50)" in pine
