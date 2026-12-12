import pytest

from src.backtest.funded_account_compliance import (
    BREACHED,
    SURVIVED,
    UNKNOWN,
    ComplianceTracker,
    EquityRange,
)


def observation(ts, session, low, high):
    return EquityRange(ts, session, low, high)


def test_intratrade_daily_loss_crossing_breaches_even_if_trade_recovers():
    tracker = ComplianceTracker()
    tracker.observe(observation("10:00", "2026-01-05", -1000.0, 100.0))
    tracker.close_trade(50.0)
    assert tracker.status == BREACHED
    assert tracker.receipt()["breach_rule"] == "max_daily_loss"


def test_exact_trailing_boundary_is_a_breach():
    tracker = ComplianceTracker()
    tracker.observe(observation("10:00", "2026-01-05", 600.0, 2500.0))
    tracker.close_trade(2400.0)
    tracker.observe(observation("10:05", "2026-01-05", 500.0, 2450.0))
    assert tracker.status == BREACHED
    assert tracker.receipt()["breach_rule"] == "max_trailing_drawdown"


def test_same_minute_new_peak_and_floor_crossing_is_unknown_not_survived():
    tracker = ComplianceTracker(max_daily_loss=10000.0)
    tracker.observe(observation("10:00", "2026-01-05", -500.0, 2000.0))
    assert tracker.status == UNKNOWN
    assert tracker.receipt()["account_breached"] is None


def test_session_transition_resets_daily_floor_but_preserves_trailing_peak():
    tracker = ComplianceTracker()
    tracker.observe(observation("15:00", "2026-01-05", -100.0, 500.0))
    tracker.close_trade(400.0)
    tracker.observe(observation("10:00", "2026-01-06", -599.0, 450.0))
    assert tracker.status == SURVIVED
    tracker.observe(observation("10:01", "2026-01-06", -600.0, 450.0))
    assert tracker.status == BREACHED
    assert tracker.receipt()["breach_rule"] == "max_daily_loss"


def test_fee_can_drive_exact_boundary_breach():
    tracker = ComplianceTracker()
    # The equity range supplied by the execution adapter is net of the full
    # configured round-turn fee from entry onward.
    tracker.observe(observation("10:00", "2026-01-05", -1000.0, -5.0))
    assert tracker.status == BREACHED


def test_trading_after_breach_is_rejected():
    tracker = ComplianceTracker()
    tracker.observe(observation("10:00", "2026-01-05", -1000.0, 0.0))
    with pytest.raises(RuntimeError, match="not established"):
        tracker.observe(observation("10:01", "2026-01-05", -900.0, 10.0))


def test_unknown_account_state_is_fail_closed_for_later_trades():
    tracker = ComplianceTracker(max_daily_loss=10000.0)
    tracker.observe(observation("10:00", "2026-01-05", -500.0, 2000.0))
    assert tracker.status == UNKNOWN
    assert tracker.may_trade is False
    with pytest.raises(RuntimeError, match="not established"):
        tracker.observe(observation("10:01", "2026-01-05", 0.0, 100.0))


def test_exit_minute_post_exit_range_cannot_prove_breach_or_survival():
    tracker = ComplianceTracker()
    tracker.observe(EquityRange(
        "10:00", "2026-01-05", -1500.0, 100.0,
        exposure_complete=False, known_exit_equity=50.0,
    ))
    assert tracker.status == UNKNOWN
    assert tracker.may_trade is False
    assert "post-exit movement" in tracker.receipt()["uncertainty_reasons"][0]


def test_harmless_exit_minute_uses_only_known_exit_equity_for_peak():
    tracker = ComplianceTracker()
    tracker.observe(EquityRange(
        "10:00", "2026-01-05", -100.0, 500.0,
        exposure_complete=False, known_exit_equity=25.0,
    ))
    assert tracker.status == SURVIVED
    assert tracker.peak == 25.0


def test_replay_account_risk_reports_breach_and_missing_path():
    from src.backtest.funded_account_compliance import replay_account_risk
    assert replay_account_risk(None)["status"] == "NOT_ESTABLISHED"
    rows = [
        dict(time="a", session="d1", minimum=-500.0, maximum=0.0, close_equity=-400.0, exit_minute=True),
        dict(time="b", session="d2", minimum=-1500.0, maximum=-400.0, close_equity=-1500.0, exit_minute=False),
    ]
    receipt = replay_account_risk(rows, [dict(net_pnl=-400.0), dict(net_pnl=-1100.0)])
    assert receipt["status"] == "BREACHED" and receipt["breach_rule"] == "max_daily_loss" and receipt["breach_time"] == "b"
    assert receipt["worst_session_net_usd"] == -1100.0
