import pandas as pd
import pytest

from src.research import m2k_shadow_pipeline as shadow


def _minutes() -> pd.DataFrame:
    timestamp_et = pd.date_range("2026-10-26 09:30", "2026-10-26 15:59", freq="min", tz="America/New_York")
    frame = pd.DataFrame({
        "timestamp_et": timestamp_et,
        "timestamp_utc": timestamp_et.tz_convert("UTC"),
        "open": 100.0,
        "high": 100.5,
        "low": 99.5,
        "close": 100.0,
        "volume": 10.0,
    })
    return frame


def _long_signal_frame() -> pd.DataFrame:
    frame = _minutes()
    frame.loc[frame.timestamp_et.dt.strftime("%H:%M") == "09:46", ["open", "high", "low", "close"]] = [100.0, 102.0, 99.5, 102.0]
    frame.loc[frame.timestamp_et.dt.strftime("%H:%M") == "09:47", ["open", "high", "low", "close"]] = [102.0, 102.5, 101.5, 102.2]
    frame.loc[frame.timestamp_et.dt.strftime("%H:%M") == "09:48", ["open", "high", "low", "close"]] = [102.2, 112.0, 101.5, 111.0]
    return frame


def test_frozen_identity_matches_registered_files():
    result = shadow.verify_frozen_identity()
    assert result["status"] == "MATCH"
    assert all(result["checks"].values())


def test_confirmed_breakout_is_causal_and_fills_next_bar():
    frame = _long_signal_frame()
    signal, lifecycle, failure = shadow._opening_range_signal(frame)
    assert failure is None
    assert signal["direction"] == "long"
    assert signal["signal_bar_open_time_utc"].endswith("13:46:00+00:00")
    assert signal["decision_time_utc"].endswith("13:47:00+00:00")
    trade = shadow._simulate_trade(frame, signal)
    assert trade["entry_time"].endswith("13:47:00+00:00")
    assert trade["entry_price"] == 102.1
    assert trade["exit_reason"] == "target"
    assert shadow._verify_trade_independently(trade, frame) is True
    assert [row["state"] for row in lifecycle] == [
        "market_session_admission", "opening_range", "breakout_detection"
    ]


def test_ambiguous_bar_executes_protective_stop_before_target():
    frame = _long_signal_frame()
    mask = frame.timestamp_et.dt.strftime("%H:%M") == "09:48"
    frame.loc[mask, ["high", "low"]] = [112.0, 98.0]
    signal, _, _ = shadow._opening_range_signal(frame)
    trade = shadow._simulate_trade(frame, signal)
    assert trade["exit_reason"] == "stop"
    assert trade["exit_price"] == 99.4
    assert shadow._verify_trade_independently(trade, frame) is True


def test_planned_risk_gate_uses_two_contracts_costs_and_slippage():
    signal = {"signal_close": 102.0, "stop_price": 99.5}
    expected = 2 * (2.5 * 5.0 + 2 * 0.1 * 5.0 + 1.22)
    assert shadow._planned_risk(signal) == expected
    wide = {"signal_close": 151.0, "stop_price": 100.0}
    assert shadow._planned_risk(wide) > shadow.MAX_INITIAL_RISK_USD


def test_topstep_path_enforces_intraday_buffer_and_eod_floor():
    rows = [{"simulated_trade": {
        "entry_time": "2026-10-26T13:47:00+00:00",
        "net_pnl_usd": 500.0,
        "minimum_unrealized_pnl_usd": -250.0,
    }}]
    result = shadow.topstep_summary(rows)
    assert result["minimum_mll_buffer_usd"] == 1750.0
    assert result["current_mll_floor_usd"] == 48500.0
    assert result["survived"] is True
    assert result["combine_completed"] is False


def test_zero_trades_are_not_labeled_as_account_survival():
    result = shadow.topstep_summary([])
    assert result["evaluation_status"] == "NOT_EVALUATED_NO_TRADES"
    assert result["survived"] is None


def test_no_breakout_is_recorded_as_no_signal():
    signal, lifecycle, failure = shadow._opening_range_signal(_minutes())
    assert signal is None
    assert failure == "no_confirmed_breakout_before_11_et"
    assert lifecycle[-1]["status"] == "no_signal"


def test_cli_returns_nonzero_when_shadow_has_unresolved_issues(monkeypatch):
    monkeypatch.setattr(shadow, "daily_collect", lambda _date=None: {"unresolved_issues": ["provider_failure"]})
    monkeypatch.setattr("sys.argv", ["m2k_shadow_pipeline"])
    with pytest.raises(SystemExit) as exc:
        shadow.main()
    assert exc.value.code == 2
