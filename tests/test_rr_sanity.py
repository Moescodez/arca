"""Tests for backtest R/R sanity (Phase 14.5)."""

from __future__ import annotations

import pytest

from src.backtest.pattern_backtester import (
    PatternBacktestConfig,
    PatternBacktestResult,
    format_pattern_accuracy_report,
    summarize_pattern_accuracy,
)
from src.backtest.rr_sanity import (
    MAX_RR_PLANNED,
    MIN_STOP_DISTANCE_PCT,
    cap_target_to_max_rr,
    compute_rr_planned,
    enforce_minimum_stop,
    evaluate_rr_sanity,
    summarize_rr_stats,
)


def _trade(
    *,
    rr_planned: float,
    rr_realized: float = 0.0,
    entry: float = 100.0,
    stop: float = 95.0,
    target: float = 110.0,
    valid: bool = True,
    outlier: bool = False,
    invalid_reason: str = "",
) -> PatternBacktestResult:
    return PatternBacktestResult(
        ticker="PLTR",
        timeframe="1d",
        setup_name="Breakout",
        pattern_name="Breakout",
        indicators_used=[],
        market_phase="trending",
        entry_date="2024-06-01",
        entry_price=entry,
        stop_price=stop,
        target_price=target,
        exit_date="2024-06-05",
        exit_price=target if rr_realized > 0 else stop,
        outcome="win" if rr_realized > 0 else "loss",
        rr_planned=rr_planned,
        rr_realized=rr_realized,
        max_favorable_move=5.0,
        max_adverse_move=2.0,
        time_to_target=4 if rr_realized > 0 else None,
        false_breakout=False,
        stop_distance_pct=abs(entry - stop) / entry * 100,
        target_distance_pct=abs(target - entry) / entry * 100,
        rr_outlier=outlier,
        invalid_reason=invalid_reason,
        valid_for_summary=valid,
    )


def test_near_zero_stop_distance_is_invalid():
    _, _, _, valid, reason = evaluate_rr_sanity(
        entry_price=100.0,
        stop_price=99.99,
        target_price=110.0,
        direction="bullish",
        rr_planned=10000.0,
    )
    assert valid is False
    assert "stop_too_tight" in reason


def test_rr_planned_above_max_is_outlier():
    _, _, outlier, valid, reason = evaluate_rr_sanity(
        entry_price=100.0,
        stop_price=99.0,
        target_price=110.5,
        direction="bullish",
        rr_planned=10.5,
    )
    assert outlier is True
    assert valid is True
    assert reason == ""


def test_outliers_do_not_distort_displayed_average():
    trades = [
        _trade(rr_planned=2.0, rr_realized=2.0, valid=True),
        _trade(rr_planned=2.0, rr_realized=-1.0, valid=True),
        _trade(rr_planned=50.0, rr_realized=1.0, valid=True, outlier=True),
    ]
    report = summarize_pattern_accuracy(trades, PatternBacktestConfig(tickers=["PLTR"]))
    assert report.raw_average_rr_planned == pytest.approx(18.0)
    assert report.median_rr_planned == 2.0
    assert report.average_rr_planned == 2.0
    assert report.capped_average_rr_planned == pytest.approx(4.6667, rel=1e-3)
    assert report.rr_outliers == 1


def test_median_rr_calculation():
    trades = [
        _trade(rr_planned=1.5, valid=True),
        _trade(rr_planned=2.0, valid=True),
        _trade(rr_planned=3.0, valid=True),
    ]
    stats = summarize_rr_stats(trades)
    assert stats.median_rr_planned == 2.0


def test_invalid_trades_excluded_from_summary_but_counted():
    trades = [
        _trade(rr_planned=2.0, valid=True),
        _trade(rr_planned=99.0, valid=False, invalid_reason="stop_too_tight_0.01pct"),
    ]
    report = summarize_pattern_accuracy(trades, PatternBacktestConfig(tickers=["PLTR"]))
    assert report.total_trades == 2
    assert report.valid_trades == 1
    assert report.invalid_trades == 1
    assert sum(report.outcomes.values()) == 1


def test_normal_trades_still_work():
    trades = [
        _trade(rr_planned=2.0, rr_realized=2.0, valid=True),
        _trade(rr_planned=2.0, rr_realized=-1.0, valid=True),
    ]
    report = summarize_pattern_accuracy(trades, PatternBacktestConfig(tickers=["PLTR"]))
    text = format_pattern_accuracy_report(report)
    assert report.valid_trades == 2
    assert report.median_rr_planned == 2.0
    assert "Valid trades: 2" in text


def test_enforce_minimum_stop_widens_tight_stop():
    stop = enforce_minimum_stop(100.0, 99.9, "bullish", min_pct=MIN_STOP_DISTANCE_PCT)
    assert stop == pytest.approx(99.5)


def test_cap_target_limits_extreme_rr():
    target = cap_target_to_max_rr(100.0, 95.0, 200.0, "bullish", max_rr=MAX_RR_PLANNED)
    assert compute_rr_planned(100.0, 95.0, target) == pytest.approx(MAX_RR_PLANNED)


def test_zero_stop_distance_invalid():
    _, _, _, valid, reason = evaluate_rr_sanity(
        entry_price=100.0,
        stop_price=100.0,
        target_price=110.0,
        direction="bullish",
        rr_planned=0.0,
    )
    assert valid is False
    assert reason in ("zero_stop_distance", "invalid_bullish_geometry")
