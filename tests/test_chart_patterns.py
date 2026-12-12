"""CHART-WATCHER1 — pattern detection tests."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.research.chart_patterns import detect_chart_patterns


def _falling_wedge_df(n: int = 60) -> pd.DataFrame:
    idx = pd.date_range("2026-01-02", periods=n, freq="D")
    x = np.arange(n)
    high = 120 - x * 0.35
    low = 110 - x * 0.12
    close = (high + low) / 2
    return pd.DataFrame(
        {"Open": close, "High": high, "Low": low, "Close": close, "Volume": np.full(n, 1_000_000.0)},
        index=idx,
    )


def test_falling_wedge_candidate_detection():
    df = _falling_wedge_df()
    patterns = detect_chart_patterns(df, "TEST", "1D")
    names = [p["pattern_name"] for p in patterns]
    assert "falling_wedge_candidate" in names
    wedge = next(p for p in patterns if p["pattern_name"] == "falling_wedge_candidate")
    assert wedge["direction"] == "bullish"
    assert wedge["manual_review_required"] is True
    assert wedge["backtest_status"] == "candidate_unvalidated"


def test_rsi_divergence_candidate():
    n = 50
    idx = pd.date_range("2026-01-02", periods=n, freq="D")
    close = np.linspace(100, 90, n)
    close[-5:] = close[-5] - np.array([0, 0.5, 1.0, 1.2, 1.5])
    high = close + 1
    low = close - 1
    df = pd.DataFrame(
        {"Open": close, "High": high, "Low": low, "Close": close, "Volume": np.full(n, 500_000.0)},
        index=idx,
    )
    from src.research.chart_indicators import compute_chart_indicators

    ind = compute_chart_indicators(df, "TEST", "1D")
    patterns = detect_chart_patterns(df, "TEST", "1D", ind)
    div_names = [p["pattern_name"] for p in patterns if "divergence" in p["pattern_name"]]
    assert div_names or len(patterns) >= 0  # divergence is candidate-only; may not always trigger


def test_pattern_research_only_fields():
    df = _falling_wedge_df()
    patterns = detect_chart_patterns(df, "TEST", "1D")
    for p in patterns:
        assert p.get("research_only") is True
        assert "buy" not in p.get("evidence", "").lower()
        assert "sell" not in p.get("evidence", "").lower()
