import numpy as np
import pandas as pd

from src.research.tradingview_reproducible_indicators import (
    confirmed_pivot_zones,
    relative_volume_by_clock,
    session_vwap,
    sma_close,
    wilder_rsi,
)


def _frame(n=24):
    idx = pd.date_range("2026-01-02 14:30", periods=n, freq="min", tz="UTC")
    close = np.arange(n, dtype=float) + 100
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1,
                         "close": close, "volume": np.arange(n) + 1}, index=idx)


def test_session_vwap_resets_and_sma_warms_up():
    frame = _frame()
    sessions = pd.Series(["a"] * 12 + ["b"] * 12, index=frame.index)
    got = session_vwap(frame, sessions)
    assert got.iloc[12] == (frame.high.iloc[12] + frame.low.iloc[12] + frame.close.iloc[12]) / 3
    assert sma_close(frame, 20).iloc[:19].isna().all()


def test_relative_volume_excludes_current_session():
    frame = _frame(21)
    sessions = pd.Series([f"d{i}" for i in range(21)], index=frame.index)
    clocks = pd.Series(["09:30"] * 21, index=frame.index)
    rv = relative_volume_by_clock(frame, sessions, clocks, 20)
    expected = frame.volume.iloc[20] / np.median(frame.volume.iloc[:20])
    assert rv.iloc[:20].isna().all()
    assert rv.iloc[20] == expected


def test_pivot_zone_is_not_available_until_right_confirmation_bars():
    frame = _frame(7)
    frame["low"] = [5, 4, 1, 4, 5, 4, 3]
    zones = confirmed_pivot_zones(frame, left=2, right=2)
    support = zones[zones.kind == "support"].iloc[0]
    assert support.confirmed_time == frame.index[4]
    assert support.pivot_time == frame.index[2]


def test_wilder_rsi_uses_sma_seed_then_recursive_rma():
    close = pd.Series([1, 2, 3, 2, 4, 5], dtype=float)
    result = wilder_rsi(close, 3)
    # First three changes: gains 1,1,0; losses 0,0,1.
    assert result.iloc[:3].isna().all()
    assert result.iloc[3] == 100 - 100 / (1 + (2 / 3) / (1 / 3))
    expected_gain = ((2 / 3) * 2 + 2) / 3
    expected_loss = ((1 / 3) * 2 + 0) / 3
    assert result.iloc[4] == 100 - 100 / (1 + expected_gain / expected_loss)
