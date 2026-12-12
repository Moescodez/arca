"""QQQ orchestrator — backward-compat tests delegating to ticker_orchestrator."""

from __future__ import annotations

import json
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta
from src.research import ticker_orchestrator as orch


def _stable_ohlcv_df(days: int = 250) -> pd.DataFrame:
    dates = pd.date_range(end="2026-06-26", periods=days, freq="B")
    base = 380.0 + np.arange(days, dtype=float) * 0.42
    noise = np.sin(np.arange(days) * 0.17) * 1.8
    close = base + noise
    high = close + 1.2
    low = close - 1.1
    open_ = close - 0.15
    volume = 45_000_000 + (np.arange(days) % 7) * 1_250_000
    volume[-1] = 72_000_000
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


@pytest.fixture
def ohlcv_df() -> pd.DataFrame:
    return _stable_ohlcv_df(250)


@pytest.fixture
def fetch_meta(ohlcv_df: pd.DataFrame) -> OhlcvFetchMeta:
    return OhlcvFetchMeta(
        ticker="QQQ",
        period="1y",
        interval="1d",
        source="mock",
        dataframe=ohlcv_df.copy(),
    )


class TestIndicatorHelpers:
    def test_sma_windows(self, ohlcv_df: pd.DataFrame):
        close = ohlcv_df["Close"]
        assert orch._sma(close, 20) == round(float(close.tail(20).mean()), 2)

    def test_rsi_14(self, ohlcv_df: pd.DataFrame):
        close_arr = ohlcv_df["Close"].astype(float).values
        assert orch._rsi(close_arr, 14) is not None


class TestRunQqqResearchExport:
    def test_unified_state_json_export(self, tmp_path, ohlcv_df: pd.DataFrame):
        out_dir = tmp_path / "QQQ"
        out_path = out_dir / "unified_state.json"

        def _mock_fetch_ohlcv(ticker, lookback_days):
            return ohlcv_df.copy(), []

        mock_holdings = {
            "source": "fallback",
            "top_holdings": [{"symbol": "MSFT", "weight_pct": 9.2}],
        }

        with (
            patch.object(orch, "_output_dir", return_value=out_dir),
            patch.object(orch, "_output_path", return_value=out_path),
            patch.object(orch, "_fetch_ohlcv", side_effect=_mock_fetch_ohlcv),
            patch.object(orch, "_fetch_interval_ohlcv", return_value=(ohlcv_df.resample("W-FRI").agg({
                "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
            }).dropna(), [])),
            patch.object(orch, "_fetch_macro_close", side_effect=[(16.5, True), (4.1, True)]),
            patch.object(orch, "_fetch_holdings", return_value=mock_holdings),
        ):
            result = orch.run_qqq_research()

        assert result["status"] == "ok"
        assert result["ticker"] == "QQQ"
        assert out_path.is_file()
        assert (out_dir / "analyst_evaluations.json").is_file()

    def test_fetch_ohlcv_uses_yahoo_mock(self, fetch_meta: OhlcvFetchMeta):
        with patch.object(orch, "YahooDataFetcher") as mock_cls:
            mock_cls.return_value.get_data_with_meta.return_value = fetch_meta
            df, missing = orch._fetch_ohlcv("QQQ", 250)
        assert missing == []
        assert len(df) == 250
        mock_cls.return_value.get_data_with_meta.assert_called_once_with("QQQ", period="1y", interval="1d")
