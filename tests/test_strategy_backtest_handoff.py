"""Tests for strategy backtest handoff into scan records."""

from __future__ import annotations

import json
from pathlib import Path

from unittest.mock import patch

from src.journal.backtest_context import enrich_record_with_backtest_context
from src.journal.strategy_backtest_handoff import apply_strategy_backtest_handoff
from src.processors.indicators import IndicatorSnapshot


def _indicator() -> IndicatorSnapshot:
    return IndicatorSnapshot(
        ticker="ZZZZTEST",
        timeframe="1D",
        price=100.0,
        ema_20=101.0,
        ema_50=99.0,
        ema_200=95.0,
        rsi=55.0,
        rsi_divergence="none",
        macd=0.1,
        macd_signal=0.0,
        macd_hist=0.1,
        vwap=100.0,
        atr=2.0,
        bollinger_pct=0.5,
        stoch_k=50.0,
        stoch_d=50.0,
        obv=1_000_000.0,
        obv_trend="rising",
        ichimoku_cloud="above_cloud",
        fib_38_2=98.0,
        fib_50=97.0,
        fib_61_8=96.0,
        pivot_s1=94.0,
        pivot_r1=106.0,
        keltner_upper=104.0,
        keltner_lower=96.0,
        trend="bullish",
        trend_strength=0.6,
        volume_regime="normal",
        support=95.0,
        resistance=105.0,
        date="2026-06-20",
    )


class _EmptyLookup:
    available = False
    source = ""


def test_apply_handoff_from_pattern_cache(tmp_path, monkeypatch):
    cache_dir = tmp_path / "data" / "cache" / "backtests"
    cache_dir.mkdir(parents=True)
    cache_dir.joinpath("ZZZZTEST_pattern_backtest.json").write_text(
        json.dumps(
            {
                "ticker": "ZZZZTEST",
                "dependability_label": "DEVELOPING",
                "sample_size": 18,
                "historical_win_rate": 0.611,
                "false_breakout_rate": 77.8,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("src.journal.strategy_backtest_handoff.ROOT", tmp_path)
    monkeypatch.setattr("src.journal.strategy_backtest_handoff.BACKTEST_CACHE", cache_dir)

    record = {"ticker": "ZZZZTEST", "trade_bias": "long", "backtest_context_available": False}
    with patch("src.research.ticker_data.load_artifact", return_value=None):
        out = apply_strategy_backtest_handoff(record)

    assert out["backtest_context_available"] is True
    assert out["historical_dependability_label"] == "DEVELOPING"
    assert out["historical_sample_size"] == 18
    assert out["historical_win_rate"] == 61.1
    assert out["backtest_handoff_source"] == "pattern_backtest_cache"


def test_enrich_record_uses_handoff_when_lookup_empty(tmp_path, monkeypatch):
    cache_dir = tmp_path / "data" / "cache" / "backtests"
    cache_dir.mkdir(parents=True)
    cache_dir.joinpath("ZZZZTEST_pattern_backtest.json").write_text(
        json.dumps(
            {
                "ticker": "ZZZZTEST",
                "dependability_label": "DEVELOPING",
                "sample_size": 18,
                "historical_win_rate": 0.611,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("src.journal.strategy_backtest_handoff.ROOT", tmp_path)
    monkeypatch.setattr("src.journal.strategy_backtest_handoff.BACKTEST_CACHE", cache_dir)

    record = {"ticker": "ZZZZTEST", "trade_bias": "long"}
    with patch("src.research.ticker_data.load_artifact", return_value=None):
        out = enrich_record_with_backtest_context(
            record,
            lookup=_EmptyLookup(),  # type: ignore[arg-type]
            patterns=[],
            indicators=_indicator(),
        )
    assert out["historical_dependability_label"] == "DEVELOPING"
