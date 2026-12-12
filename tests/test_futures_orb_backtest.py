import pandas as pd

from src.backtest.futures_orb_backtest import (
    _bootstrap_ci, _execute, _find_fvg, _metrics, _tick_ceil, _tick_floor,
)


def test_tick_rounding_is_directionally_conservative():
    assert _tick_floor(100.24, .25) == 100.0
    assert _tick_ceil(100.01, .25) == 100.25


def test_empty_metrics_are_not_zero_edge_claims():
    metrics = _metrics([])
    assert metrics["sample_size"] == 0
    assert metrics["win_rate"] is None
    assert metrics["expectancy_r"] is None
    assert _bootstrap_ci([]) is None


def _five_minute_frame() -> pd.DataFrame:
    index = pd.date_range("2026-01-05 09:30", periods=19, freq="5min", tz="America/New_York")
    return pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0,
                         "close": 100.0, "volume": 1.0}, index=index)


def test_fvg_window_includes_0945_confirmation():
    frame = _five_minute_frame()
    frame.loc[frame.index[2], "low"] = 100.25
    result = _find_fvg(frame, "long", 0.25)
    assert result is not None
    assert result["signal_time"].strftime("%H:%M") == "09:45"


def test_fvg_window_excludes_1100_confirmation():
    frame = _five_minute_frame()
    frame.loc[:, "high"] = 101.0
    frame.loc[frame.index[-1], "low"] = 101.25
    assert _find_fvg(frame, "long", 0.25) is None


def test_risk_rejection_occurs_before_order_or_fill():
    diagnostics = {"funded_risk_rejected": 0, "entry_orders_generated": 0}
    trace = {}
    trade = _execute(
        pd.DataFrame(), product="NQ", direction="long",
        fvg={"near": 20001.0, "far": 20000.0, "signal_time": pd.Timestamp("2026-01-05 10:00", tz="America/New_York")},
        or_high=20002.0, or_low=19970.0, volume_ratio=2.0, regime="sideways",
        diagnostics=diagnostics, trace=trace,
    )
    assert trade is None
    assert diagnostics["funded_risk_rejected"] == 1
    assert diagnostics["entry_orders_generated"] == 0
    assert trace["first_failing_condition"] == "funded_risk_limit"
    assert trace["entry_order_generated"] is False


def _execution_frame(rows):
    frame = pd.DataFrame(rows)
    frame["timestamp_et"] = pd.to_datetime(frame.pop("time"), utc=True).dt.tz_convert("America/New_York")
    frame["timestamp_utc"] = frame.timestamp_et.dt.tz_convert("UTC")
    frame["selected_contract"] = "MESH26"
    frame["session_end_date"] = "2026-01-05"
    return frame


def test_long_target_on_limit_fill_minute_is_deferred_until_causally_available():
    frame = _execution_frame([
        {"time": "2026-01-05T15:00:00Z", "open": 105, "high": 110, "low": 100, "close": 104},
        {"time": "2026-01-05T15:01:00Z", "open": 104, "high": 107, "low": 103, "close": 106},
    ])
    diagnostics = {"entry_orders_generated": 0, "entry_limits_touched": 0, "limit_filled": 0,
                   "trades_created": 0, "ambiguous_fill_bar_targets_deferred": 0}
    trace = {}
    trade = _execute(
        frame, product="ES", direction="long",
        fvg={"near": 101.0, "far": 99.5, "signal_time": frame.timestamp_et.iloc[0]},
        or_high=106.0, or_low=99.0, volume_ratio=2.0, regime="sideways",
        diagnostics=diagnostics, trace=trace,
    )
    assert trade is not None
    assert trade.exit_reason == "target"
    assert trade.exit_time == frame.timestamp_utc.iloc[1].isoformat()
    assert diagnostics["ambiguous_fill_bar_targets_deferred"] == 1
    assert trace["fill_bar_target_deferred"] is True


def test_short_target_on_limit_fill_minute_is_deferred_until_causally_available():
    frame = _execution_frame([
        {"time": "2026-01-05T15:00:00Z", "open": 95, "high": 100, "low": 90, "close": 96},
        {"time": "2026-01-05T15:01:00Z", "open": 96, "high": 97, "low": 93, "close": 94},
    ])
    diagnostics = {"entry_orders_generated": 0, "entry_limits_touched": 0, "limit_filled": 0,
                   "trades_created": 0, "ambiguous_fill_bar_targets_deferred": 0}
    trade = _execute(
        frame, product="ES", direction="short",
        fvg={"near": 99.0, "far": 100.5, "signal_time": frame.timestamp_et.iloc[0]},
        or_high=101.0, or_low=94.0, volume_ratio=2.0, regime="sideways",
        diagnostics=diagnostics,
    )
    assert trade is not None
    assert trade.exit_reason == "target"
    assert trade.exit_time == frame.timestamp_utc.iloc[1].isoformat()
    assert diagnostics["ambiguous_fill_bar_targets_deferred"] == 1
