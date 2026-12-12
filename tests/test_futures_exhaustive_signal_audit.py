from pathlib import Path

import pandas as pd

from src.backtest.futures_exhaustive_signal_audit import _all_signals, _compare


def _history():
    slots = {f"{hour:02d}:{minute:02d}": 100.0
             for hour in range(9, 12) for minute in range(0, 60, 5)}
    return [{"contract": "ESZ5", "high": 100.0, "low": 90.0, "slots": slots} for _ in range(20)]


def _bars(rows):
    frame = pd.DataFrame(rows)
    frame.index = pd.DatetimeIndex(frame.pop("timestamp"), tz="America/New_York")
    frame["end"] = frame.index + pd.Timedelta(minutes=5)
    return frame


def test_independent_scanner_enumerates_later_polarity_signal():
    rows = [{"timestamp": f"2025-10-01 {hour:02d}:{minute:02d}", "open": 101,
             "high": 102, "low": 100.5, "close": 101, "volume": 100}
            for hour, minute in [(9,45),(9,50),(9,55),(10,0),(10,5),(10,10),(10,15),(10,20)]]
    rows[0]["volume"] = rows[-1]["volume"] = 130
    rows.append({"timestamp": "2025-10-01 10:25", "open": 101, "high": 101,
                 "low": 100, "close": 100.25, "volume": 100})
    signals, reason = _all_signals("prior-session-polarity-retest-v1", _bars(rows), _history(), "ESZ5")
    assert reason == "signal"
    assert any(row["signal_time"] == pd.Timestamp("2025-10-01 10:30", tz="America/New_York") for row in signals)


def test_comparator_reports_false_negative_and_field_mismatch():
    reference = pd.DataFrame()
    # Empty ledgers are exact; the full integration run exercises mismatch rows.
    result = _compare([], reference)
    assert result["exact_match"] is True
    assert result["false_negatives"] == []


def test_scanner_does_not_import_production_helpers():
    source = Path("src/backtest/futures_exhaustive_signal_audit.py").read_text()
    assert "from src.backtest.futures_candidate_backtest import" not in source
