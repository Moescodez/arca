import pandas as pd

from src.backtest.indicator_filter_experiment import BASE_SPEC, CONFIGS, PLAN, _execute, _scan_candidates


def _bars():
    index = pd.date_range("2026-01-05 09:30", periods=12, freq="5min", tz="America/New_York")
    bars = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
                         "volume": 100.0, "vwap": 100.0}, index=index)
    bars["end"] = bars.index + pd.Timedelta(minutes=5)
    return bars


def _history(contract="NQH6"):
    return [{"contract": contract, "slots": {"10:00": 100.0, "10:05": 100.0}}
            for _ in range(20)]


def test_frozen_family_has_exactly_five_configurations():
    assert len(CONFIGS) == 5
    assert PLAN["broker_execution_enabled"] is False


def test_strict_sma_equality_rejects_then_later_aligned_signal_can_enter():
    bars = _bars()
    # Keep the 19 closes immediately preceding the first decision at 101.0 so
    # a 101.0 decision close is exactly equal to SMA20.  The deliberately low
    # synthetic highs make that same close an opening-range breakout.
    bars.loc[:, "close"] = 101.0
    bars.loc[:, "high"] = 100.5
    bars.loc[bars.index[6], ["close", "high", "volume"]] = [101.0, 101.0, 150.0]
    bars.loc[bars.index[7], ["close", "high", "volume"]] = [101.5, 101.5, 150.0]
    closes = [101.0] * 19
    signal, decisions = _scan_candidates(bars, _history(), "NQH6", closes, "C_directional_sma20")
    assert decisions[0]["reason"] == "directional_sma20_failed"
    assert signal is not None
    assert signal["time"] == bars.loc[bars.index[7], "end"]


def test_relative_volume_threshold_is_fixed_and_current_bar_excluded():
    bars = _bars()
    bars.loc[bars.index[6], ["close", "high", "volume"]] = [101.0, 101.0, 149.0]
    signal, decisions = _scan_candidates(bars, _history(), "NQH6", [], "B_elevated_rvol")
    assert signal is None
    assert decisions[0]["relative_volume"] == 1.49
    assert decisions[0]["reason"] == "elevated_relative_volume_failed"


def test_cost_ticks_affect_entry_risk_and_ambiguous_bar_is_stop_first():
    timestamp_et = pd.Timestamp("2026-01-05 10:05", tz="America/New_York")
    timestamp_utc = timestamp_et.tz_convert("UTC")
    minutes = pd.DataFrame([{
        "timestamp_et": timestamp_et, "timestamp_utc": timestamp_utc,
        "open": 100.0, "high": 104.0, "low": 98.0, "close": 100.0,
        "volume": 10.0, "selected_contract": "NQH6", "session_end_date": "2026-01-05",
    }])
    signal = {"direction": "long", "time": timestamp_et,
              "stop_extreme": 99.0, "target": None}
    base, status = _execute(BASE_SPEC, "NQ", minutes, signal, "test", slippage=1, commission=5.0)
    stressed, stressed_status = _execute(
        BASE_SPEC, "NQ", minutes, signal, "test", slippage=2, commission=5.0)
    assert status == stressed_status == "trade_closed"
    assert base.exit_reason == stressed.exit_reason == "stop"
    assert base.entry_price == 100.25
    assert base.initial_risk_usd == 40.0
    assert base.net_pnl_usd == -40.0
    assert stressed.entry_price == 100.50
    assert stressed.initial_risk_usd == 50.0
    assert stressed.net_pnl_usd == -50.0
