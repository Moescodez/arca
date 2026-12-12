from __future__ import annotations

import pandas as pd

from src.backtest.tradingview_orb15_analysis import TradeRecord
from src.backtest.tradingview_orb15_refinement_analysis import replay_topstep


def _trade(number: int, day: str, pnl: float, mae: float) -> TradeRecord:
    return TradeRecord(
        trade_number=number,
        entry_time=pd.Timestamp(f"{day} 10:00"),
        exit_time=pd.Timestamp(f"{day} 11:00"),
        pnl_usd=pnl,
        adverse_excursion_usd=mae,
        commission_usd=1.22,
    )


def test_topstep_replay_trails_only_at_end_of_day_and_reports_buffer() -> None:
    result = replay_topstep([
        _trade(1, "2025-01-02", 500.0, -100.0),
        _trade(2, "2025-01-03", -250.0, -300.0),
    ])

    assert result["daily_path"][0]["next_floor_usd"] == 48_500.0
    assert result["daily_path"][1]["next_floor_usd"] == 48_500.0
    assert result["minimum_intratrade_buffer_usd"] == 1_700.0
    assert not result["breached"]


def test_unrealized_breach_is_interval_bounded_not_given_a_fake_timestamp() -> None:
    result = replay_topstep([_trade(1, "2025-01-02", -100.0, -2_100.0)])

    assert result["breached"]
    assert result["first_breach"]["exact_timestamp"] is None
    assert "interval" in result["first_breach"]["timestamp_precision"]


def test_consistency_adjusts_profit_target() -> None:
    result = replay_topstep([
        _trade(1, "2025-01-02", 2_000.0, -50.0),
        _trade(2, "2025-01-03", 1_500.0, -50.0),
    ])

    assert result["profit_target_met"]
    assert result["adjusted_consistency_target_usd"] == round(2_000.0 / 0.55, 2)
    assert not result["consistency_met"]
