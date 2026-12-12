import pandas as pd

from src.backtest.futures_candidate_backtest import _execute, _signals_for_session


def _bar_frame(rows):
    frame = pd.DataFrame(rows)
    frame.index = pd.DatetimeIndex(frame.pop("timestamp"), tz="America/New_York")
    frame["end_time"] = frame.index + pd.Timedelta(minutes=5)
    return frame


def _history(contract="ESZ5", high=100.0, low=90.0):
    return [{"contract": contract, "high": high, "low": low,
             "slots": {f"{hour:02d}:{minute:02d}": 100.0
                       for hour in range(9, 12) for minute in range(0, 60, 5)}}
            for _ in range(20)]


def test_polarity_retest_requires_breakout_volume_and_subsequent_retest():
    five = _bar_frame([
        {"timestamp": "2025-10-01 09:45", "open": 99, "high": 101, "low": 99,
         "close": 100.5, "volume": 130},
        {"timestamp": "2025-10-01 09:50", "open": 100.5, "high": 101, "low": 100,
         "close": 100.25, "volume": 100},
    ])
    signals = list(_signals_for_session("prior-session-polarity-retest-v1", five, _history(), "ESZ5"))
    assert signals[0][0] == "long"
    assert signals[0][1] == pd.Timestamp("2025-10-01 09:55", tz="America/New_York")


def test_polarity_scanner_does_not_stop_after_unretested_earlier_breakout():
    rows = [{"timestamp": f"2025-10-01 {hour:02d}:{minute:02d}", "open": 101,
             "high": 102, "low": 100.5, "close": 101, "volume": 100}
            for hour, minute in [(9,45),(9,50),(9,55),(10,0),(10,5),(10,10),(10,15),(10,20)]]
    rows[0]["volume"] = 130
    rows[-1]["volume"] = 130
    rows.append({"timestamp": "2025-10-01 10:25", "open": 101, "high": 101,
                 "low": 100, "close": 100.25, "volume": 100})
    five = _bar_frame(rows)
    signals = list(_signals_for_session("prior-session-polarity-retest-v1", five, _history(), "ESZ5"))
    assert signals and signals[0][1] == pd.Timestamp("2025-10-01 10:30", tz="America/New_York")


def test_contraction_breakout_uses_three_strictly_contracting_bars():
    rows = []
    for minute in range(30, 60, 5):
        rows.append({"timestamp": f"2025-10-01 09:{minute:02d}", "open": 95, "high": 100,
                     "low": 90, "close": 95, "volume": 100})
    rows[-3:] = [
        {"timestamp": "2025-10-01 09:45", "open": 96, "high": 99, "low": 95, "close": 97, "volume": 100},
        {"timestamp": "2025-10-01 09:50", "open": 97, "high": 99, "low": 96, "close": 98, "volume": 100},
        {"timestamp": "2025-10-01 09:55", "open": 98, "high": 99, "low": 97, "close": 98, "volume": 100},
    ]
    rows.append({"timestamp": "2025-10-01 10:00", "open": 99, "high": 101, "low": 98,
                 "close": 100.25, "volume": 150})
    signals = list(_signals_for_session("opening-range-contraction-volume-breakout-v1", _bar_frame(rows), _history(), "ESZ5"))
    assert signals and signals[0][0] == "long"


def test_failed_breakout_must_close_one_tick_back_inside():
    five = _bar_frame([
        {"timestamp": "2025-10-01 09:45", "open": 99, "high": 100.25, "low": 98,
         "close": 99.75, "volume": 130},
    ])
    signals = list(_signals_for_session("prior-session-failed-breakout-v1", five, _history(), "ESZ5"))
    assert signals and signals[0][0] == "short"


def test_execution_uses_next_minute_slippage_and_stop_before_target():
    times = pd.date_range("2025-10-01 10:00", periods=3, freq="min", tz="America/New_York")
    session = pd.DataFrame({
        "timestamp_et": times, "timestamp_utc": times.tz_convert("UTC"),
        "open": [100, 100.25, 100], "high": [100.5, 103, 100.5],
        "low": [99.5, 98, 99.5], "close": [100.25, 100, 100],
        "selected_contract": ["ESZ5"] * 3, "session_end_date": ["2025-10-01"] * 3,
    })
    trade = _execute(candidate_id="x", spec_hash="h", product="ES", session=session,
                     split="development", direction="long", signal_time=times[1], stop_extreme=98.75)
    assert trade is not None
    assert trade.entry_time == times[1].tz_convert("UTC").isoformat()
    assert trade.entry_price == 100.5
    assert trade.exit_reason == "stop"
    assert trade.exit_price == 98.25
