from collections import deque

import pandas as pd

from src.backtest import equity_orb15_data as data


def test_warmup_is_exactly_twenty_full_sessions():
    sessions = data._warmup_sessions()
    assert len(sessions) == 20
    assert sessions[0] == "2025-02-14"
    assert sessions[-1] == "2025-03-14"
    assert "2025-02-17" not in sessions


def test_reference_policy_excludes_etf_reit_and_explicit_ticker():
    assert data.EXPECTED_EXCHANGES == {"XNAS", "XNYS"}
    assert "NVDA" in data.EXPLICIT_TICKER_EXCLUSIONS


def test_all_sessions_does_not_open_validation_or_holdout():
    sessions = data.all_sessions()
    assert len(sessions) == 219
    assert sessions[-1] == "2026-01-02"
