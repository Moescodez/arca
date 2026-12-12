from __future__ import annotations

import pandas as pd

from src.research.advanced_price_action.stage1_analysis import add_volume_states


def test_relative_volume_uses_only_63_prior_same_clock_observations() -> None:
    frame = pd.DataFrame({
        "bar_start_et": pd.date_range(
            "2025-01-01 10:00", periods=64, freq="D", tz="America/New_York"
        ),
        "volume": [100.0] * 63 + [150.0],
    })
    result = add_volume_states(frame, 63)
    assert result.loc[:62, "volume_state"].eq("UNKNOWN").all()
    assert result.loc[63, "volume_baseline_count"] == 63
    assert result.loc[63, "relative_volume"] == 1.5
    assert result.loc[63, "volume_state"] == "ELEVATED_VOLUME"

