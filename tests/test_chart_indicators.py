"""CHART-WATCHER1 — indicator calculation tests."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.research.chart_indicators import (
    _atr,
    _bar_vwap,
    _ema,
    _rsi,
    _sma,
    _vwap_snapshot,
    compute_chart_indicators,
    detect_support_resistance_zones,
    resample_ohlcv,
)


def _make_ohlcv(n: int = 120, start: float = 100.0, drift: float = 0.05) -> pd.DataFrame:
    idx = pd.date_range("2026-01-02 09:30", periods=n, freq="15min")
    close = start + np.cumsum(np.random.default_rng(42).normal(drift, 0.4, n))
    high = close + np.abs(np.random.default_rng(1).normal(0.3, 0.1, n))
    low = close - np.abs(np.random.default_rng(2).normal(0.3, 0.1, n))
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    vol = np.random.default_rng(3).integers(100_000, 500_000, n).astype(float)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol},
        index=idx,
    )


def test_sma_ema_calculation():
    close = np.arange(1, 51, dtype=float)
    sma = _sma(close, 20)
    assert not np.isnan(sma[-1])
    assert np.isnan(sma[0])
    ema = _ema(close, 20)
    assert not np.isnan(ema[-1])


def test_rsi_calculation():
    close = 100 + np.cumsum(np.abs(np.random.default_rng(99).normal(0.5, 0.1, 60)))
    rsi = _rsi(close, 14)
    assert rsi[-1] > 50


def test_atr_calculation():
    n = 40
    high = np.linspace(101, 120, n)
    low = high - 2
    close = (high + low) / 2
    atr = _atr(high, low, close, 14)
    assert not np.isnan(atr[-1])
    assert atr[-1] > 0


def test_vwap_missing_handled_safely():
    df = _make_ohlcv(30)
    df["Volume"] = 0
    ind = compute_chart_indicators(df, "TEST", "15m")
    assert ind["status"] == "ok"
    assert ind["vwap"]["available"] is False
    assert any("VWAP unavailable" in w for w in ind.get("warnings") or [])


def test_intraday_vwap_is_anchored_to_latest_session_only():
    idx = pd.to_datetime(
        [
            "2026-01-02 15:45",
            "2026-01-02 16:00",
            "2026-01-05 09:30",
            "2026-01-05 09:45",
        ]
    )
    df = pd.DataFrame(
        {
            "Open": [10.0, 10.0, 20.0, 30.0],
            "High": [10.0, 10.0, 20.0, 30.0],
            "Low": [10.0, 10.0, 20.0, 30.0],
            "Close": [10.0, 10.0, 20.0, 30.0],
            "Volume": [100.0, 100.0, 100.0, 300.0],
        },
        index=idx,
    )

    snapshot = _vwap_snapshot(df, "15m")

    assert snapshot["value"] == pytest.approx(27.5)
    assert snapshot["measurement_type"] == "session_bar_vwap_proxy"
    assert snapshot["window_bars"] == 2
    assert snapshot["anchor_start"].startswith("2026-01-05")
    assert snapshot["trade_level_order_flow"] is False


def test_daily_vwap_is_explicit_rolling_proxy_not_session_vwap():
    idx = pd.date_range("2026-01-01", periods=25, freq="B")
    price = np.arange(1.0, 26.0)
    df = pd.DataFrame(
        {
            "Open": price,
            "High": price,
            "Low": price,
            "Close": price,
            "Volume": np.ones(25),
        },
        index=idx,
    )

    snapshot = _vwap_snapshot(df, "1D")

    assert snapshot["value"] == pytest.approx(np.mean(price[-20:]))
    assert snapshot["measurement_type"] == "rolling_bar_vwap_proxy"
    assert snapshot["window_bars"] == 20
    assert "session" not in snapshot["measurement_type"]
    assert snapshot["evidence_class"] == "aggregate_bar_proxy"


def test_bar_vwap_hand_calculation_uses_typical_price_and_volume():
    df = pd.DataFrame(
        {
            "High": [12.0, 22.0],
            "Low": [8.0, 18.0],
            "Close": [10.0, 20.0],
            "Volume": [1.0, 3.0],
        }
    )
    assert _bar_vwap(df) == pytest.approx(17.5)


def test_45m_resample_from_15m():
    df = _make_ohlcv(96)
    resampled = resample_ohlcv(df, "45min")
    assert len(resampled) < len(df)
    assert len(resampled) >= 20
    ind = compute_chart_indicators(resampled, "TEST", "45m", fetch_meta={"resampled": True, "resample_rule": "45min"})
    assert ind["status"] == "ok"
    assert ind["ohlcv_meta"]["resampled"] is True


def test_support_resistance_detection():
    df = _make_ohlcv(80)
    zones = detect_support_resistance_zones(df, timeframe="1D")
    assert zones
    assert all("price" in z and "type" in z for z in zones)
    assert all(z["source_method"] for z in zones)


def test_insufficient_data_status():
    df = _make_ohlcv(5)
    ind = compute_chart_indicators(df, "TEST", "1D")
    assert ind["status"] == "insufficient_data"


def test_no_buy_sell_language_in_output():
    df = _make_ohlcv(60)
    ind = compute_chart_indicators(df, "TEST", "1D")
    blob = str(ind).lower()
    for word in ("buy now", "sell now", "trade now", "execute"):
        assert word not in blob
