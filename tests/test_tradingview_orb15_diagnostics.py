from __future__ import annotations

from src.backtest.tradingview_orb15_diagnostics import scan_confirmed_breakout


def test_nq_one_minute_zero_trade_funnel_is_fully_reconciled() -> None:
    result = scan_confirmed_breakout("NQ", 1)

    assert result["admitted_sessions_after_registered_exclusions"] == 195
    assert result["eligible_first_breakout_signals"] == 192
    assert result["entry_window_exclusions"] == 3
    assert result["incomplete_opening_ranges"] == 0
    assert result["no_breakout_sessions"] == 0
    assert result["minimum_modeled_initial_risk_usd"] == 840.0
    assert result["maximum_modeled_initial_risk_usd"] == 7140.0
    assert result["risk_cap_rejections"] == 192
    assert result["emulator_margin_rejections"] == 0
    assert result["accepted_orders"] == 0


def test_nq_margin_check_is_not_misreported_as_the_zero_trade_cause() -> None:
    result = scan_confirmed_breakout("NQ", 1)

    assert result["maximum_emulator_margin_required_usd"] < 50_000.0
    assert result["diagnostic_conclusion"].startswith("all eligible first breakouts")
