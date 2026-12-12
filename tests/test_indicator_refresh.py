"""Owner-approved 1D indicator refresh before the ThesisIQ morning forecasts. Bars are ENGINEERING FIXTURES."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from src.research import chart_indicators as ci


def _bars(last_day: str, n: int = 60) -> pd.DataFrame:
    idx = pd.bdate_range(end=last_day, periods=n)
    close = 100 + np.cumsum(np.sin(np.arange(n)))
    return pd.DataFrame({"Open": close, "High": close + 2, "Low": close - 2, "Close": close, "Volume": 1e6}, index=idx)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "CHART_WATCH_CACHE_DIR", tmp_path)
    old = {"ticker": "FIXT", "timeframe": "1D", "status": "ok", "bar_date": "2026-06-12 00:00:00", "volatility": {"atr_14": 9.9}}
    (tmp_path / "FIXT_1D_indicators.json").write_text(json.dumps(old))
    return tmp_path


def test_refresh_replaces_a_stale_snapshot_with_completed_bars(cache, monkeypatch):
    monkeypatch.setattr(ci, "fetch_ohlcv_for_timeframe", lambda t, tf, safe, refresh: (_bars("2026-11-11"), {"source": "fixture"}))
    out = ci.refresh_indicator_cache("FIXT", now=datetime(2026, 11, 12, 13, 0, tzinfo=timezone.utc))
    assert out["status"] == "ok" and out["saved"] and out["previous_bar_date"] == "2026-06-12" and out["bar_date"] == "2026-11-11"
    saved = ci.load_indicators_cache("FIXT", "1D")
    assert saved["bar_date"].startswith("2026-11-11") and abs(saved["volatility"]["atr_14"] - out["atr_14"]) < 1e-12


def test_a_bar_still_forming_today_is_dropped(cache, monkeypatch):
    monkeypatch.setattr(ci, "fetch_ohlcv_for_timeframe", lambda t, tf, safe, refresh: (_bars("2026-11-12"), {"source": "fixture"}))
    out = ci.refresh_indicator_cache("FIXT", now=datetime(2026, 11, 12, 15, 0, tzinfo=timezone.utc))    # 10:00 ET
    assert out["dropped_forming_bar"] == "2026-11-12" and out["bar_date"] == "2026-11-11"
    after_close = ci.refresh_indicator_cache("FIXT", now=datetime(2026, 11, 12, 22, 0, tzinfo=timezone.utc))
    assert after_close["bar_date"] == "2026-11-12" and "dropped_forming_bar" not in after_close


def test_a_failed_fetch_never_touches_the_existing_cache(cache, monkeypatch):
    before = (cache / "FIXT_1D_indicators.json").read_text()
    monkeypatch.setattr(ci, "fetch_ohlcv_for_timeframe", lambda t, tf, safe, refresh: (pd.DataFrame(), {"warnings": ["no bars"]}))
    out = ci.refresh_indicator_cache("FIXT", now=datetime(2026, 11, 12, 13, 0, tzinfo=timezone.utc))
    assert out["status"] == "fetch_failed" and not out["saved"] and (cache / "FIXT_1D_indicators.json").read_text() == before
    monkeypatch.setattr(ci, "fetch_ohlcv_for_timeframe", lambda t, tf, safe, refresh: (_bars("2026-11-11", n=10), {}))
    assert ci.refresh_indicator_cache("FIXT")["status"] == "not_ok" and (cache / "FIXT_1D_indicators.json").read_text() == before
