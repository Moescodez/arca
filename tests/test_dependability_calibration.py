"""Tests for dependability calibration and timeframe validation (Phase 14.8)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.backtest.pattern_backtester import (
    GroupAccuracy,
    PatternBacktestConfig,
    PatternBacktestEngine,
    PatternBacktestResult,
    map_timeframe,
    resample_ohlcv,
    summarize_pattern_accuracy,
)
from src.backtest.report_ranking import (
    build_timeframe_validation,
    compute_dependability_score,
    dependability_label,
    false_breakout_rate,
    meets_dependable_gates,
)


def _group(
    *,
    sample: int,
    wins: int,
    losses: int = 0,
    false_breakouts: int = 0,
    avg_rr_realized: float = 1.0,
    confidence: str = "HIGH",
) -> GroupAccuracy:
    g = GroupAccuracy(key="test")
    g.sample_size = sample
    g.wins = wins
    g.losses = losses or (sample - wins)
    g.false_breakouts = false_breakouts
    g.avg_rr_realized = avg_rr_realized
    g.confidence = confidence
    g.false_breakout_rate = false_breakout_rate(g)
    g.dependability_score = compute_dependability_score(g)
    g.dependability_label = dependability_label(g, g.dependability_score)
    return g


def test_six_of_six_cannot_be_dependable():
    g = _group(sample=6, wins=6, avg_rr_realized=1.2, false_breakouts=0, confidence="LOW")
    assert g.dependability_label == "PROMISING"


def test_three_of_three_cannot_be_dependable():
    g = _group(sample=3, wins=3, avg_rr_realized=2.0, false_breakouts=0)
    assert g.dependability_label == "INSUFFICIENT"


def test_high_false_breakout_blocks_dependable():
    g = _group(sample=40, wins=25, false_breakouts=20, avg_rr_realized=0.8, confidence="HIGH")
    assert false_breakout_rate(g) >= 45
    assert g.dependability_label != "DEPENDABLE"


def test_negative_rr_blocks_dependable():
    g = _group(sample=40, wins=30, avg_rr_realized=-0.2, false_breakouts=5, confidence="HIGH")
    assert g.dependability_label != "DEPENDABLE"


def test_weak_rr_blocks_dependable():
    g = _group(sample=40, wins=30, avg_rr_realized=0.3, false_breakouts=5, confidence="HIGH")
    assert not meets_dependable_gates(g)
    assert g.dependability_label != "DEPENDABLE"


def test_dependable_requires_all_gates():
    g = _group(sample=35, wins=20, avg_rr_realized=0.8, false_breakouts=10, confidence="HIGH")
    assert meets_dependable_gates(g)
    assert g.dependability_label == "DEPENDABLE"


def test_map_timeframe_separates_intervals():
    assert map_timeframe("15m", "6mo") == ("60d", "15m")
    assert map_timeframe("30m", "6mo") == ("60d", "30m")
    assert map_timeframe("1d", "6mo") == ("6mo", "1d")
    assert map_timeframe("1h", "6mo")[1] == "1h"
    assert map_timeframe("15m", "6mo") != map_timeframe("1d", "6mo")


def test_timeframe_aggregation_separates_trades():
    trades = [
        PatternBacktestResult(
            ticker="SOXL",
            timeframe="15m",
            setup_name="Breakout",
            pattern_name="Breakout",
            indicators_used=[],
            market_phase="trending",
            entry_date="2024-06-01",
            entry_price=100,
            stop_price=95,
            target_price=110,
            exit_date="2024-06-05",
            exit_price=110,
            outcome="win",
            rr_planned=2,
            rr_realized=2,
            max_favorable_move=5,
            max_adverse_move=2,
            time_to_target=4,
            false_breakout=False,
            valid_for_summary=True,
        ),
        PatternBacktestResult(
            ticker="SOXL",
            timeframe="1d",
            setup_name="Breakout",
            pattern_name="Breakout",
            indicators_used=[],
            market_phase="trending",
            entry_date="2024-07-01",
            entry_price=100,
            stop_price=95,
            target_price=110,
            exit_date="2024-07-05",
            exit_price=95,
            outcome="loss",
            rr_planned=2,
            rr_realized=-1,
            max_favorable_move=1,
            max_adverse_move=5,
            time_to_target=None,
            false_breakout=True,
            valid_for_summary=True,
        ),
    ]
    rows = build_timeframe_validation(
        trades,
        interval_by_timeframe={"15m": "15m", "1d": "1d"},
    )
    by_tf = {f"{r.ticker}:{r.timeframe}": r for r in rows}
    assert by_tf["SOXL:15m"].trade_count == 1
    assert by_tf["SOXL:1d"].trade_count == 1
    assert by_tf["SOXL:15m"].data_interval == "15m"
    assert by_tf["SOXL:1d"].data_interval == "1d"


class _IntervalFetcher:
    """Returns distinct bar counts per interval to prove separate aggregation."""

    def get_data(self, ticker: str, period: str, interval: str):
        bars = {"15m": 800, "30m": 400, "1h": 500, "1d": 120}.get(interval, 100)
        idx = pd.date_range("2025-01-01", periods=bars, freq="15min" if interval == "15m" else "D")
        if interval != "15m" and interval != "1d":
            idx = pd.date_range("2025-01-01", periods=bars, freq="h")
        rng = np.random.default_rng(hash(interval) % 2**32)
        close = 50 + np.cumsum(rng.normal(0, 0.5, len(idx)))
        frame = pd.DataFrame(
            {
                "Open": close,
                "High": close + 0.5,
                "Low": close - 0.5,
                "Close": close,
                "Volume": rng.integers(1_000_000, 2_000_000, len(idx)),
            },
            index=idx,
        )
        return frame


def test_engine_produces_different_timeframe_counts():
    engine = PatternBacktestEngine(fetcher=_IntervalFetcher())
    config = PatternBacktestConfig(
        tickers=["SOXL"],
        timeframes=["15m", "30m", "1d"],
        period="6mo",
        min_confidence=0.4,
        cooldown_bars=1,
        lookback_bars=30,
    )
    results, missing = engine.run(config)
    report = summarize_pattern_accuracy(results, config, missing_data=missing)
    counts = {row["timeframe"]: row["trade_count"] for row in report.timeframe_validation}
    if "15m" in counts and "1d" in counts:
        assert counts["15m"] != counts["1d"] or report.by_timeframe["15m"].avg_rr_realized != report.by_timeframe["1d"].avg_rr_realized
