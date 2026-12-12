from __future__ import annotations

import pandas as pd

from src.research.advanced_price_action.stage1_analysis import add_trend_features
from src.research.advanced_price_action.stage1_spec import build_stage1_spec


def test_pivot_is_unavailable_until_two_right_bars_close() -> None:
    times = pd.date_range("2025-01-02 14:30", periods=9, freq="min", tz="UTC")
    frame = pd.DataFrame({
        "selected_contract": ["M2KH5"] * 9,
        "close": [10, 11, 12, 11, 10, 9, 10, 11, 10],
        "high": [11, 12, 15, 12, 11, 10, 11, 12, 11],
        "low": [9, 10, 11, 10, 9, 8, 9, 10, 9],
        "bar_start_utc": times,
    })
    result = add_trend_features(frame, build_stage1_spec())
    assert result.loc[:3, "confirmed_high_price"].isna().all()
    assert result.loc[4, "confirmed_high_price"] == 15
    assert result.loc[4, "confirmed_high_source_pos"] == 2

