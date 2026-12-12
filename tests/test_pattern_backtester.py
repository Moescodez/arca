"""Tests for automated pattern backtester (Phase 14)."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.backtest.pattern_backtester import (
    PatternBacktestConfig,
    PatternBacktestEngine,
    PatternBacktestResult,
    confidence_label,
    format_pattern_accuracy_report,
    pattern_matches_filter,
    summarize_pattern_accuracy,
    write_pattern_reports,
    _resolve_trade_levels,
    _simulate_trade,
)
from src.processors.patterns import PatternMatch

def _make_ohlcv(rows: int = 120, *, start: float = 100.0, drift: float = 0.2) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=rows, freq="D")
    close = start + np.cumsum(np.random.default_rng(42).normal(drift, 1.0, rows))
    high = close + np.abs(np.random.default_rng(43).normal(0.5, 0.2, rows))
    low = close - np.abs(np.random.default_rng(44).normal(0.5, 0.2, rows))
    open_ = close + np.random.default_rng(45).normal(0, 0.3, rows)
    high = np.maximum(high, np.maximum(open_, close))
    low = np.minimum(low, np.minimum(open_, close))
    vol = np.random.default_rng(46).integers(1_000_000, 5_000_000, rows)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
        index=idx,
    )


class MockFetcher:
    def __init__(self, data: pd.DataFrame):
        self.data = data

    def get_data(self, ticker: str, period: str, interval: str) -> pd.DataFrame:
        if ticker == "MISSING":
            return pd.DataFrame()
        return self.data.copy()


def test_pattern_result_schema_fields():
    expected = {
        "ticker",
        "timeframe",
        "setup_name",
        "pattern_name",
        "indicators_used",
        "market_phase",
        "entry_date",
        "entry_price",
        "stop_price",
        "target_price",
        "exit_date",
        "exit_price",
        "outcome",
        "rr_planned",
        "rr_realized",
        "max_favorable_move",
        "max_adverse_move",
        "time_to_target",
        "false_breakout",
        "stop_distance_pct",
        "target_distance_pct",
        "rr_outlier",
        "invalid_reason",
        "valid_for_summary",
        "direction", "signal_date", "exit_reason", "gross_rr_realized", "return_pct", "cost_pct",
    }
    assert {f.name for f in fields(PatternBacktestResult)} == expected


def test_win_rate_calculation():
    trades = [
        PatternBacktestResult(
            ticker="PLTR",
            timeframe="1d",
            setup_name="Breakout",
            pattern_name="Breakout",
            indicators_used=["rsi_confirmation"],
            market_phase="trending",
            entry_date="2024-06-01",
            entry_price=100,
            stop_price=95,
            target_price=110,
            exit_date="2024-06-05",
            exit_price=110,
            outcome="win",
            rr_planned=2.0,
            rr_realized=2.0,
            max_favorable_move=10,
            max_adverse_move=2,
            time_to_target=4,
            false_breakout=False,
        ),
        PatternBacktestResult(
            ticker="PLTR",
            timeframe="1d",
            setup_name="Breakout",
            pattern_name="Breakout",
            indicators_used=["rsi_confirmation"],
            market_phase="trending",
            entry_date="2024-06-10",
            entry_price=100,
            stop_price=95,
            target_price=110,
            exit_date="2024-06-12",
            exit_price=95,
            outcome="loss",
            rr_planned=2.0,
            rr_realized=-1.0,
            max_favorable_move=1,
            max_adverse_move=5,
            time_to_target=None,
            false_breakout=True,
        ),
    ]
    config = PatternBacktestConfig(tickers=["PLTR"])
    report = summarize_pattern_accuracy(trades, config)
    assert report.by_pattern["Breakout"].wins == 1
    assert report.by_pattern["Breakout"].losses == 1
    assert report.by_pattern["Breakout"].win_rate == 50.0
    assert report.by_indicator["rsi_confirmation"].win_rate == 50.0


def test_false_breakout_calculation():
    df = _make_ohlcv(10, start=50)
    df.loc[df.index[2], "Low"] = 48.0
    outcome, _, _, _, _, _, false_breakout, _, _ = _simulate_trade(
        df,
        1,
        "bullish",
        50.0,
        45.0,
        60.0,
        max_hold_bars=5,
        false_breakout_bars=3,
    )
    assert false_breakout is True
    assert outcome in ("win", "loss", "breakeven")


def test_confidence_labels():
    assert confidence_label(30) == "HIGH"
    assert confidence_label(10) == "MEDIUM"
    assert confidence_label(5) == "LOW"
    assert confidence_label(4) == "INSUFFICIENT"


def test_missing_data_does_not_crash():
    engine = PatternBacktestEngine(fetcher=MockFetcher(_make_ohlcv()))
    config = PatternBacktestConfig(tickers=["PLTR", "MISSING"], period="6mo")
    results, missing = engine.run(config)
    assert "MISSING:1d" in missing
    assert isinstance(results, list)


def test_pattern_filter_triangle_alias():
    assert pattern_matches_filter("Ascending Triangle", ["triangle"])
    assert pattern_matches_filter("Bear Flag", ["bearish pattern"])
    assert not pattern_matches_filter("Bull Flag", ["triangle"])


def test_backtest_engine_runs_on_synthetic_data():
    engine = PatternBacktestEngine(fetcher=MockFetcher(_make_ohlcv(150)))
    config = PatternBacktestConfig(
        tickers=["PLTR"],
        timeframes=["1d"],
        period="6mo",
        min_confidence=0.4,
        cooldown_bars=1,
    )
    results, missing = engine.run(config)
    assert missing == []
    assert isinstance(results, list)


def test_accuracy_report_format():
    trades = [
        PatternBacktestResult(
            ticker="PLTR",
            timeframe="1d",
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
            rr_planned=2.0,
            rr_realized=2.0,
            max_favorable_move=10,
            max_adverse_move=2,
            time_to_target=4,
            false_breakout=False,
        )
    ]
    report = summarize_pattern_accuracy(trades, PatternBacktestConfig(tickers=["PLTR"]))
    text = format_pattern_accuracy_report(report)
    assert "PATTERN ACCURACY REPORT" in text
    assert "Breakout" in text


def test_write_pattern_reports(tmp_path):
    trades = [
        PatternBacktestResult(
            ticker="PLTR",
            timeframe="1d",
            setup_name="Breakout",
            pattern_name="Breakout",
            indicators_used=["volume_confirmation"],
            market_phase="trending",
            entry_date="2024-06-01",
            entry_price=100,
            stop_price=95,
            target_price=110,
            exit_date="2024-06-05",
            exit_price=110,
            outcome="win",
            rr_planned=2.0,
            rr_realized=2.0,
            max_favorable_move=10,
            max_adverse_move=2,
            time_to_target=4,
            false_breakout=False,
        )
    ]
    config = PatternBacktestConfig(tickers=["PLTR"])
    report = summarize_pattern_accuracy(trades, config)
    paths = write_pattern_reports(trades, report, output_dir=str(tmp_path))
    assert paths["accuracy_json"].endswith(".json")
    assert paths["results_csv"].endswith(".csv")
    assert (tmp_path / Path(paths["accuracy_json"]).name).exists()


def test_entry_stop_target_rules():
    idx = pd.date_range("2024-01-01", periods=5, freq="D")
    df = pd.DataFrame(
        {
            "Open": [100, 101, 102, 103, 104],
            "High": [101, 102, 103, 104, 105],
            "Low": [99, 100, 101, 102, 103],
            "Close": [100.5, 101.5, 102.5, 103.5, 104.5],
            "Volume": [1_000_000] * 5,
        },
        index=idx,
    )
    match = PatternMatch(
        pattern="Breakout",
        direction="bullish",
        confidence=0.7,
        risk_reward=2.0,
        entry_price=102.5,
        stop_loss=98.0,
        target_price=112.0,
        description="test",
    )
    snap = type("Snap", (), {"price": 102.5, "support": 97.0, "resistance": 110.0})()
    config = PatternBacktestConfig(
        tickers=["PLTR"],
        entry_rule="next_open",
        stop_rule="percent",
        target_rule="fixed_rr",
        stop_pct=5.0,
        target_rr=2.0,
    )
    entry, stop, target, entry_idx = _resolve_trade_levels(df, 2, match, snap, config)
    assert entry_idx == 3
    assert entry == 103.0
    assert stop == pytest.approx(97.85)
    assert target == pytest.approx(113.3)
