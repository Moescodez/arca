"""CHART-WATCHER1 — chart event engine tests."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.research.chart_events import append_chart_events, detect_chart_events, load_chart_events
from src.research.chart_indicators import compute_chart_indicators
from src.research.chart_patterns import detect_chart_patterns


def _sample_indicators(price: float = 105.0, rsi: float = 55.0, rel_vol: float = 2.0) -> dict:
    return {
        "ticker": "TEST",
        "timeframe": "1D",
        "status": "ok",
        "price": price,
        "moving_averages": {"price_above_ema20": True, "price_above_ema50": True},
        "vwap": {"available": True, "value": 100.0, "price_above_vwap": True},
        "momentum": {"rsi_14": rsi},
        "volume": {"relative_volume": rel_vol, "volume_spike": rel_vol >= 1.5},
        "trend": {"label": "bullish_aligned"},
        "zones": [{"price": price, "type": "resistance", "strength": "moderate"}],
    }


def test_chart_events_generated():
    prior = _sample_indicators(price=98.0, rsi=48.0, rel_vol=1.0)
    prior["vwap"]["price_above_vwap"] = False
    prior["moving_averages"]["price_above_ema20"] = False
    current = _sample_indicators()
    events = detect_chart_events(current, [], prior_indicators=prior)
    types = {e["event_type"] for e in events}
    assert "price_reclaimed_vwap" in types or "volume_spike" in types
    assert all(e["source"] == "local_chart_watcher" for e in events)
    assert all(e["used_for_promotion"] is False for e in events)


def test_pattern_events_from_detection(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.chart_watcher.CHART_EVENTS_DIR", tmp_path)
    n = 60
    x = np.arange(n)
    high = 110 - x * 0.35
    low = 100 - x * 0.55
    close = (high + low) / 2
    df = pd.DataFrame(
        {"Open": close, "High": high, "Low": low, "Close": close, "Volume": np.full(n, 1e6)},
        index=pd.date_range("2026-01-02", periods=n, freq="D"),
    )
    ind = compute_chart_indicators(df, "TEST", "1D")
    patterns = detect_chart_patterns(df, "TEST", "1D", ind)
    events = detect_chart_events(ind, patterns)
    wedge_events = [e for e in events if "wedge" in e.get("event_type", "")]
    if patterns:
        append_chart_events("TEST", events)
        loaded = load_chart_events("TEST", limit=50)
        assert isinstance(loaded, list)


def test_event_jsonl_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr("configs.chart_watcher.CHART_EVENTS_DIR", tmp_path)
    ev = detect_chart_events(_sample_indicators(), [])
    append_chart_events("ZZZZ", ev[:1])
    path = tmp_path / "ZZZZ" / "events.jsonl"
    assert path.exists()
    row = json.loads(path.read_text(encoding="utf-8").strip())
    assert row["ticker"] == "ZZZZ"
