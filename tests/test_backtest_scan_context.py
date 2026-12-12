"""Tests for Phase 15 backtest context in live scan."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_ticker_handoff(monkeypatch):
    monkeypatch.setattr("src.journal.strategy_backtest_handoff.load_ticker_backtest_artifacts", lambda ticker: [])

from src.backtest.accuracy_lookup import AccuracyLookup, find_latest_accuracy_report
from src.journal.backtest_context import (
    build_backtest_context_for_ticker,
    enrich_record_with_backtest_context,
    format_backtest_context_console,
)
from src.journal.scan_summary import build_scan_summary, format_scan_summary_console
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch


SAMPLE_REPORT = {
    "by_pattern": {
        "Bull Flag": {
            "sample_size": 33,
            "wins": 19,
            "losses": 14,
            "win_rate_pct": 57.58,
            "false_breakout_rate": 54.55,
            "avg_rr_realized": 0.681,
            "confidence": "HIGH",
            "dependability_label": "WEAK",
            "dependability_score": 12.0,
        },
        "Double Bottom": {
            "sample_size": 18,
            "wins": 16,
            "losses": 2,
            "win_rate_pct": 88.89,
            "false_breakout_rate": 44.44,
            "avg_rr_realized": 0.2725,
            "confidence": "MEDIUM",
            "dependability_label": "DEVELOPING",
            "dependability_score": 55.0,
        },
    },
    "by_combo": {
        "Bull Flag + EMA bull trend, OBV rising": {
            "sample_size": 8,
            "wins": 4,
            "losses": 4,
            "win_rate_pct": 50.0,
            "false_breakout_rate": 25.0,
            "avg_rr_realized": 1.6607,
            "confidence": "LOW",
            "dependability_label": "PROMISING",
            "dependability_score": 47.0,
        },
        "Breakout + EMA bear trend, OBV rising, RSI confirmation": {
            "sample_size": 6,
            "wins": 0,
            "losses": 6,
            "win_rate_pct": 0.0,
            "false_breakout_rate": 100.0,
            "avg_rr_realized": -0.4797,
            "confidence": "LOW",
            "dependability_label": "AVOID",
            "dependability_score": -85.2,
        },
    },
    "best_timeframes": ["1d"],
    "best_combos": ["Bull Flag + EMA bull trend, OBV rising"],
    "avoid_list": [
        "Breakout",
        "Breakout + EMA bear trend, OBV rising, RSI confirmation",
    ],
}


@pytest.fixture
def lookup(tmp_path):
    path = tmp_path / "pattern_accuracy_20260601.json"
    path.write_text(json.dumps(SAMPLE_REPORT), encoding="utf-8")
    return AccuracyLookup(json.loads(path.read_text()), source=str(path))


def _snap(**overrides) -> IndicatorSnapshot:
    defaults = dict(
        ticker="SOXL",
        timeframe="1D",
        price=100.0,
        ema_20=98.0,
        ema_50=95.0,
        ema_200=90.0,
        rsi=58.0,
        rsi_divergence="none",
        macd=1.0,
        macd_signal=0.5,
        macd_hist=0.5,
        vwap=99.0,
        atr=1.5,
        bollinger_pct=0.6,
        stoch_k=60.0,
        stoch_d=55.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud_bullish",
        fib_38_2=97.0,
        fib_50=98.0,
        fib_61_8=99.0,
        pivot_s1=97.0,
        pivot_r1=115.0,
        keltner_upper=103.0,
        keltner_lower=97.0,
        trend="strong_bullish",
        trend_strength=0.85,
        volume_regime="high",
        support=97.0,
        resistance=112.0,
        date="2026-06-01",
    )
    defaults.update(overrides)
    return IndicatorSnapshot(**defaults)


def test_find_latest_accuracy_report(tmp_path):
    older = tmp_path / "pattern_accuracy_20260101.json"
    newer = tmp_path / "pattern_accuracy_20260601.json"
    older.write_text("{}", encoding="utf-8")
    newer.write_text("{}", encoding="utf-8")
    assert find_latest_accuracy_report(tmp_path) == newer


def test_pattern_matching(lookup):
    stat = lookup.pattern_stats("bull flag")
    assert stat is not None
    assert stat.win_rate_pct == 57.58
    assert stat.sample_size == 33


def test_combo_matching(lookup):
    key = "Bull Flag + EMA bull trend, OBV rising"
    stat = lookup.combo_stats(key)
    assert stat is not None
    assert stat.dependability_label == "PROMISING"


def test_no_report_fallback():
    lookup = AccuracyLookup(None)
    record = {"ticker": "SOXL", "trade_bias": "long"}
    enrich_record_with_backtest_context(record, lookup=lookup, patterns=[], indicators=_snap())
    assert record["backtest_context_available"] is False
    assert "run pattern backtest first" in record["backtest_context_note"].lower()
    assert record["backtest_warning"] == "NO_REPORT"


def test_avoid_label_in_scan_context(lookup):
    patterns = [
        PatternMatch(
            pattern="Breakout",
            direction="bearish",
            confidence=0.7,
            risk_reward=2.0,
            entry_price=100,
            stop_loss=105,
            target_price=90,
            description="test",
        )
    ]
    snap = _snap(rsi=40, obv_trend="rising", ema_20=90, ema_200=95)
    ctx = build_backtest_context_for_ticker(
        lookup=lookup,
        patterns=patterns,
        indicators=snap,
        trade_bias="short",
    )
    assert ctx["avoid_label"] == "AVOID"
    assert "avoid" in ctx["backtest_context_note"].lower()


def test_json_includes_backtest_context(lookup):
    patterns = [
        PatternMatch(
            pattern="Bull Flag",
            direction="bullish",
            confidence=0.7,
            risk_reward=2.0,
            entry_price=100,
            stop_loss=95,
            target_price=110,
            description="test",
        )
    ]
    record = {"ticker": "SOXL", "trade_bias": "long", "setup_label": "B", "data_status": "OK", "risk_status": "OK"}
    enrich_record_with_backtest_context(record, lookup=lookup, patterns=patterns, indicators=_snap())
    assert record["backtest_context_available"] is True
    assert record["backtest_context"]
    assert record["matched_pattern_stats"]
    assert record["accuracy_report_source"]


def test_scan_summary_backtest_sections(lookup):
    record = {
        "ticker": "SOXL",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": False,
        "backtest_context_available": True,
        "matched_patterns": ["Double Bottom"],
        "historical_dependability_label": "DEVELOPING",
        "historical_win_rate": 88.89,
        "historical_sample_size": 18,
    }
    summary = build_scan_summary([record], accuracy_lookup=lookup)
    text = format_scan_summary_console(summary)
    assert summary["backtest_report_available"] is True
    assert "Backtest history" in text


def test_console_output_format(lookup):
    record = {
        "ticker": "SOXL",
        "trade_bias": "long",
        "backtest_context_available": True,
        "matched_pattern_stats": [
            {
                "key": "Bull Flag",
                "win_rate_pct": 57.58,
                "sample_size": 33,
                "dependability_label": "WEAK",
            }
        ],
        "matched_combo_stats": [],
        "historical_false_breakout_rate": 54.55,
        "historical_avg_realized_rr": 0.681,
        "backtest_context_note": "historically weak — avoid or wait for confirmation",
    }
    text = format_backtest_context_console(record)
    assert "Backtest context:" in text
    assert "Bull Flag" in text
    assert "False breakout" in text
