import pandas as pd

from src.backtest.futures_admission import _rth_expected


def test_expected_rth_uses_schedule_close_and_marks_early_close():
    schedule = pd.DataFrame([
        {"session_end_date": "2026-07-03", "event": "close", "timestamp": pd.Timestamp("2026-07-03T17:15:00Z")},
    ])
    expected, label = _rth_expected("2026-07-03", schedule)
    assert label == "early_close"
    assert len(expected) == 225
    assert expected[0] == pd.Timestamp("2026-07-03T13:30:00Z")


def test_expected_regular_rth_has_390_minutes():
    schedule = pd.DataFrame([
        {"session_end_date": "2026-07-06", "event": "close", "timestamp": pd.Timestamp("2026-07-06T22:00:00Z")},
    ])
    expected, label = _rth_expected("2026-07-06", schedule)
    assert label == "regular"
    assert len(expected) == 390
