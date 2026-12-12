"""CHART-WATCHER1 — orchestrator and safe loop tests."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd

from src.research.chart_watcher import (
    build_chart_evidence_summary,
    format_chart_watch_console,
    run_chart_watch_for_ticker,
    run_chart_watch_loop,
)


def _fake_df(n: int = 80) -> pd.DataFrame:
    close = 100 + np.cumsum(np.random.default_rng(7).normal(0.1, 0.5, n))
    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Close": close,
            "Volume": np.full(n, 250_000.0),
        },
        index=pd.date_range("2026-01-02 09:30", periods=n, freq="15min"),
    )


def test_run_chart_watch_for_ticker_mocked():
    meta = {"source": "test", "warnings": []}

    def fake_fetch(sym, tf, **kwargs):
        return _fake_df(), {**meta, "timeframe": tf}

    with patch("src.research.chart_watcher.fetch_ohlcv_for_timeframe", side_effect=fake_fetch):
        state = run_chart_watch_for_ticker("TEST", ["45m", "1D"], safe=True, refresh=True)
    assert state["ticker"] == "TEST"
    assert "45m" in state["timeframes"] or "1D" in state["timeframes"]
    assert state.get("research_only_note")


def test_format_console_no_trade_language():
    payload = {
        "summary": "1/1 tickers",
        "tickers": [{"ticker": "PLTR", "status": "ok", "timeframes": {"1D": {"indicators": {"status": "ok", "price": 134, "trend": {"label": "bullish_mixed"}, "momentum": {"rsi_14": 58}}, "events": []}}}],
    }
    text = format_chart_watch_console(payload).lower()
    assert "buy" not in text or "research" in text
    assert "sell now" not in text


def test_build_chart_evidence_summary_missing():
    summary = build_chart_evidence_summary("NOTICKER999")
    assert summary["available"] is False
    assert "chart-watch" in summary["suggested_command"]


def test_watch_loop_safe_mode_no_broker_action(capsys):
    meta = {"source": "test", "warnings": []}
    call_log = []

    def fake_batch(tickers, timeframes, **kwargs):
        call_log.append(("batch", tickers, kwargs.get("safe")))
        return {"summary": "1/1", "tickers": [{"ticker": "PLTR", "status": "ok", "event_count": 0, "timeframes": {}}]}

    with patch("src.research.chart_watcher.run_chart_watch_batch", side_effect=fake_batch):
        run_chart_watch_loop(["PLTR"], ["1D"], interval_sec=30, safe=True, max_iterations=1)
    assert call_log
    assert call_log[0][2] is True
    out = capsys.readouterr().out.lower()
    assert "research-only" in out
    assert "place_order" not in out
    assert "execute_trade" not in out
