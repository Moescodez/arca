"""Tests for backtest report ranking (Phase 14.7)."""

from __future__ import annotations

from src.backtest.pattern_backtester import GroupAccuracy, PatternBacktestConfig, summarize_pattern_accuracy
from src.backtest.pattern_backtester import PatternBacktestResult
from src.backtest.report_ranking import (
    combo_display_key,
    compute_dependability_score,
    dependability_label,
    false_breakout_rate,
    rank_combos,
    rank_timeframes,
)


def _group(
    key: str,
    *,
    sample: int,
    wins: int,
    losses: int,
    false_breakouts: int = 0,
    avg_rr_realized: float = 0.0,
    confidence: str = "MEDIUM",
) -> GroupAccuracy:
    g = GroupAccuracy(key=key)
    g.sample_size = sample
    g.wins = wins
    g.losses = losses
    g.false_breakouts = false_breakouts
    g.avg_rr_realized = avg_rr_realized
    g.confidence = confidence
    g.false_breakout_rate = false_breakout_rate(g)
    g.dependability_score = compute_dependability_score(g)
    g.dependability_label = dependability_label(g, g.dependability_score)
    return g


def _trade(pattern, indicators, outcome, tf="1d", rr_realized=1.0):
    return PatternBacktestResult(
        ticker="PLTR",
        timeframe=tf,
        setup_name=pattern,
        pattern_name=pattern,
        indicators_used=indicators,
        market_phase="trending",
        entry_date="2024-06-01",
        entry_price=100,
        stop_price=95,
        target_price=110,
        exit_date="2024-06-05",
        exit_price=110 if outcome == "win" else 95,
        outcome=outcome,
        rr_planned=2.0,
        rr_realized=rr_realized,
        max_favorable_move=5,
        max_adverse_move=2,
        time_to_target=4 if outcome == "win" else None,
        false_breakout=outcome == "loss",
        valid_for_summary=True,
    )


def test_timeframe_ranking_no_overlap():
    groups = {
        "15m": _group("15m", sample=20, wins=8, losses=12, false_breakouts=14, avg_rr_realized=-0.4),
        "1h": _group("1h", sample=140, wins=30, losses=110, false_breakouts=60, avg_rr_realized=-0.2),
        "4h": _group("4h", sample=300, wins=60, losses=240, false_breakouts=130, avg_rr_realized=-0.1),
        "1d": _group("1d", sample=20, wins=10, losses=10, false_breakouts=5, avg_rr_realized=0.3, confidence="MEDIUM"),
    }
    best, worst = rank_timeframes(groups)
    assert best
    assert not set(best) & set(worst)
    assert "15m" not in best or "15m" not in worst


def test_combo_stats_calculate_correctly():
    trades = [
        _trade("Double Bottom", ["rsi_confirmation"], "win", rr_realized=2.0),
        _trade("Double Bottom", ["rsi_confirmation"], "win", rr_realized=1.5),
        _trade("Double Bottom", ["rsi_confirmation"], "loss", rr_realized=-1.0),
        _trade("Breakout", ["volume_confirmation"], "win", rr_realized=1.0),
        _trade("Breakout", ["volume_confirmation"], "loss", rr_realized=-1.0),
        _trade("Breakout", ["volume_confirmation"], "loss", rr_realized=-1.0),
    ]
    report = summarize_pattern_accuracy(trades, PatternBacktestConfig(tickers=["PLTR"]))
    db_key = combo_display_key("Double Bottom", ["rsi_confirmation"])
    assert db_key in report.by_combo
    stats = report.by_combo[db_key]
    assert stats.sample_size == 3
    assert stats.wins == 2
    assert stats.win_rate == 66.67


def test_false_breakout_penalty_lowers_dependability():
    clean = _group("clean", sample=10, wins=6, losses=4, false_breakouts=1, avg_rr_realized=0.5)
    noisy = _group("noisy", sample=10, wins=6, losses=4, false_breakouts=8, avg_rr_realized=0.5)
    assert noisy.dependability_score < clean.dependability_score


def test_low_sample_gets_insufficient():
    g = _group("x", sample=4, wins=4, losses=0, avg_rr_realized=1.0, confidence="INSUFFICIENT")
    assert g.dependability_label == "INSUFFICIENT"


def test_six_wins_is_promising_not_dependable():
    g = _group("perfect", sample=6, wins=6, losses=0, avg_rr_realized=1.0, confidence="LOW")
    assert g.dependability_label == "PROMISING"


def test_high_win_rate_negative_rr_not_dependable():
    g = _group("trap", sample=10, wins=8, losses=2, false_breakouts=2, avg_rr_realized=-0.5)
    assert g.win_rate == 80.0
    assert g.dependability_label != "DEPENDABLE"


def test_combo_display_key_format():
    assert combo_display_key("Double Bottom", ["rsi_confirmation", "obv_rising"]) == (
        "Double Bottom + OBV rising, RSI confirmation"
    )


def test_rank_combos_returns_best_and_worst():
    groups = {
        "Good + RSI confirmation": _group(
            "Good + RSI confirmation", sample=5, wins=4, losses=1, avg_rr_realized=0.8
        ),
        "Bad + volume confirmation": _group(
            "Bad + volume confirmation", sample=5, wins=1, losses=4, false_breakouts=4, avg_rr_realized=-0.6
        ),
    }
    best, worst = rank_combos(groups)
    assert "Good + RSI confirmation" in best
    assert "Bad + volume confirmation" in worst
