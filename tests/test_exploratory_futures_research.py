import pandas as pd

from src.backtest.exploratory_futures.engine import _signal
from src.backtest.exploratory_futures.specs import build_exploratory_specs


EXPECTED = {
    "explore-prior-session-liquidity-sweep-v1": "b82ddca5e434ac199aef17891b0102c6ac8a85225dcf5461a276e17f4ccd4f71",
    "explore-opening-range-continuation-v1": "7e6fd02327b326b0fc9ca9b58cb34210d7a5d8525476ae31350320e1d3ab667e",
    "explore-vwap-opening-range-reversion-v1": "7fe4659e55de3f63765eb29f3b2333fa14ec18e91815570bcd179f3c7032ba9c",
}


def _bars(rows):
    frame = pd.DataFrame(rows)
    frame.index = pd.DatetimeIndex(frame.pop("timestamp"), tz="America/New_York")
    frame["end"] = frame.index + pd.Timedelta(minutes=5)
    frame["vwap"] = frame.get("vwap", pd.Series(95.0, index=frame.index))
    return frame


def test_specs_are_frozen_development_only_and_non_executable():
    specs = build_exploratory_specs()
    assert {row["candidate_id"]: row["spec_sha256"] for row in specs} == EXPECTED
    assert all(row["data"]["partition"] == "development_only_first_50_percent" for row in specs)
    assert all(row["data"]["validation"] == "SEALED_FOR_CONFIRMATORY_TEST" for row in specs)
    assert all(row["data"]["holdout"] == "SEALED_NOT_EVALUATED" for row in specs)
    assert all(row["broker_execution_enabled"] is False for row in specs)


def test_liquidity_sweep_requires_trade_beyond_and_close_back_inside():
    bars = _bars([{"timestamp": "2025-06-01 09:35", "open": 90.5, "high": 91,
                   "low": 89.75, "close": 90.25, "volume": 100}])
    history = [{"contract": "ESM5", "high": 100.0, "low": 90.0, "slots": {}}]
    signal, reason = _signal("explore-prior-session-liquidity-sweep-v1", bars, history, "ESM5")
    assert reason == "signal"
    assert signal["direction"] == "long"


def test_opening_range_continuation_requires_same_slot_volume_history():
    rows = [{"timestamp": f"2025-06-01 09:{minute:02d}", "open": 95, "high": 100,
             "low": 90, "close": 95, "volume": 100} for minute in range(30, 60, 5)]
    rows.append({"timestamp": "2025-06-01 10:00", "open": 99, "high": 101,
                 "low": 98, "close": 100.25, "volume": 100})
    bars = _bars(rows)
    history = [{"contract": "ESM5", "slots": {"10:00": 100.0}} for _ in range(20)]
    signal, reason = _signal("explore-opening-range-continuation-v1", bars, history, "ESM5")
    assert reason == "signal"
    assert signal["direction"] == "long"


def test_vwap_reversion_target_is_signal_time_vwap():
    rows = [{"timestamp": f"2025-06-01 09:{minute:02d}", "open": 95, "high": 100,
             "low": 90, "close": 95, "volume": 100, "vwap": 95} for minute in range(30, 60, 5)]
    rows.append({"timestamp": "2025-06-01 10:00", "open": 90, "high": 92,
                 "low": 89, "close": 91, "volume": 100, "vwap": 95})
    signal, reason = _signal("explore-vwap-opening-range-reversion-v1", _bars(rows), [], "ESM5")
    assert reason == "signal"
    assert signal["direction"] == "long"
    assert signal["target"] == 95.0
