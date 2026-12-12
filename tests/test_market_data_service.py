"""Unified market data service — OHLCV + live quote policy."""

import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.data_policy import LIVE_VS_CLOSE_WARN_PCT, OHLCV_ADJUSTMENT
from src.data.market_data_service import (
    MarketDataService,
    _choose_current_price,
    _classify_freshness,
    enrich_record_with_market_data,
)
from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta


def _ohlcv(days: int = 30, last_close: float = 100.0) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.now(), periods=days, freq="D")
    close = np.full(days, last_close)
    df = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": np.full(days, 1_000_000),
        },
        index=dates,
    )
    df.attrs["ohlcv_adjustment"] = OHLCV_ADJUSTMENT
    return df


class TestChooseCurrentPrice:
    def test_uses_live_when_close_match(self):
        price, basis, delta = _choose_current_price(100.0, 100.5, "yahoo_fast_info")
        assert price == 100.5
        assert "yahoo" in basis
        assert delta is not None and delta <= LIVE_VS_CLOSE_WARN_PCT

    def test_falls_back_to_close_when_live_too_far(self, monkeypatch):
        # Outside the live session a quote 20% from the close is not trusted. Pinned: during the session the code
        # deliberately accepts it as a large-move override, which made this test depend on the wall clock.
        import src.utils.market_session as ms
        from types import SimpleNamespace
        monkeypatch.setattr(ms, "get_market_session", lambda *a, **k: SimpleNamespace(prefer_live_quotes=False))
        price, basis, delta = _choose_current_price(100.0, 120.0, "yahoo_fast_info")
        assert price == 100.0
        assert delta is not None and delta > LIVE_VS_CLOSE_WARN_PCT

    def test_no_live_uses_close(self):
        price, basis, _ = _choose_current_price(50.0, None, None)
        assert price == 50.0


class TestClassifyFreshness:
    def test_realtime_polygon(self):
        assert _classify_freshness(bar_age_days=0, live_source="polygon_snapshot", quote_vs_close_pct=0.1) == "realtime"

    def test_stale_old_bar(self):
        assert _classify_freshness(bar_age_days=10, live_source=None, quote_vs_close_pct=None) == "stale"


class TestMarketDataServiceFetch:
    def test_fetch_enriches_snapshot(self):
        svc = MarketDataService(cache_ttl=1)
        df = _ohlcv()
        with patch("src.data.multi_source_market_data.fetch_ohlcv_multi") as mock_multi:
            from src.data.data_contracts import OHLCVFrameMeta

            mock_multi.return_value = (
                df,
                OHLCVFrameMeta(
                    ticker="TEST",
                    interval="1d",
                    source="yahoo_download",
                    source_attempts=["yahoo_download:3mo"],
                ),
            )
            with patch("src.utils.market_session.effective_prefer_live", return_value=True):
                with patch.object(svc, "_fetch_live_quote", return_value=(101.0, "yahoo_fast_info", "2026-05-31T12:00:00+00:00")):
                    with patch("src.data.multi_source_market_data.enrich_snapshot_provenance", side_effect=lambda s: {}):
                        snap = svc.fetch("TEST")
        assert not snap.ohlcv.empty
        assert snap.current_price == 101.0
        assert snap.live_price == 101.0
        assert snap.data_freshness in ("realtime", "recent", "delayed")

    def test_weekend_uses_last_close_not_live(self):
        svc = MarketDataService(cache_ttl=1)
        df = _ohlcv(last_close=100.0)
        with patch("src.data.multi_source_market_data.fetch_ohlcv_multi") as mock_multi:
            from src.data.data_contracts import OHLCVFrameMeta

            mock_multi.return_value = (
                df,
                OHLCVFrameMeta(
                    ticker="TEST",
                    interval="1d",
                    source="yahoo_download",
                    source_attempts=["yahoo_download:3mo"],
                ),
            )
            with patch("src.utils.market_session.effective_prefer_live", return_value=False):
                with patch("src.data.multi_source_market_data.enrich_snapshot_provenance", side_effect=lambda s: {}):
                    snap = svc.fetch("TEST")
        assert snap.current_price == 100.0
        assert snap.live_price is None
        assert snap.market_session_phase is not None

    def test_empty_ohlcv_missing(self):
        svc = MarketDataService(cache_ttl=1)
        empty = OhlcvFetchMeta(
            ticker="EMPTY",
            period="3mo",
            interval="1d",
            source="empty",
            reason="empty",
            attempts=["yahoo_download:3mo"],
        )
        with patch.object(svc._yahoo, "get_data_with_meta", return_value=empty):
            snap = svc.fetch("EMPTY")
        assert snap.data_freshness == "missing"
        assert snap.ohlcv_failure_reason or any("OHLCV" in w for w in snap.warnings)


class TestEnrichRecord:
    def test_enrich_record_fields(self):
        from src.data.market_data_service import MarketDataSnapshot

        snap = MarketDataSnapshot(
            ticker="NVDA",
            ohlcv=_ohlcv(),
            last_bar_close=100.0,
            current_price=101.0,
            price_basis="yahoo_fast_info_blended",
            data_freshness="realtime",
            live_quote_source="yahoo_fast_info",
            quote_vs_close_pct=1.0,
        )
        record = {"ticker": "NVDA", "data_sources": {"fundamentals": "missing", "earnings": "missing"}}
        enrich_record_with_market_data(record, snap)
        assert record["data_freshness"] == "realtime"
        assert record["current_price"] == 101.0
        assert record["data_integrations"]["live_quote"] == "yahoo_fast_info"
