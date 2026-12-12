"""Phase F1 — Market data reliability tests."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data.market_data_health import detect_secret_leak_in_text, format_data_failure_line
from src.data.market_data_service import MarketDataService
from src.data_fetchers.polygon_fetcher import PolygonDataFetcher, _LOGGED_DISABLE
from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta, YahooDataFetcher
from src.utils.log_sanitize import mask_secrets


def _sample_df():
    return pd.DataFrame(
        {
            "Open": [100.0],
            "High": [101.0],
            "Low": [99.0],
            "Close": [100.5],
            "Volume": [1_000_000],
        },
        index=pd.date_range("2026-05-01", periods=1, freq="D"),
    )


class TestPolygonCircuitBreaker:
    def setup_method(self):
        _LOGGED_DISABLE.clear()

    def test_invalid_polygon_key_disables_and_masks_logged_errors(self, caplog):
        import logging

        caplog.set_level(logging.INFO)
        with patch("src.data_fetchers.polygon_fetcher.requests.Session") as session_cls:
            session = MagicMock()
            session_cls.return_value = session
            resp = MagicMock()
            resp.status_code = 403
            resp.json.return_value = {"status": "ERROR"}
            session.get.return_value = resp
            fetcher = PolygonDataFetcher(api_key="bad_key_1234567890123456", source_name="polygon")
            assert fetcher.is_disabled
            assert fetcher._request("/v2/aggs/ticker/SPY/prev") is None
            fetcher.get_realtime_quote("AMD")
            log_text = caplog.text
            assert "bad_key_1234567890123456" not in log_text
            masked_sample = mask_secrets(
                "Polygon failed https://api.polygon.io?apiKey=bad_key_1234567890123456"
            )
            assert "bad_key_1234567890123456" not in masked_sample

    def test_yahoo_fallback_when_polygon_disabled(self):
        fetcher = PolygonDataFetcher(api_key="bad_key_1234567890123456", source_name="polygon")
        fetcher._disabled = True
        fetcher._disable_reason = "http_403"
        with patch.object(fetcher._yahoo, "get_live_quote", return_value={"price": 10.0, "source": "yahoo_fast_info"}):
            q = fetcher.get_realtime_quote("AMD")
        assert q["source"] == "yahoo_quote_fallback"
        assert q.get("fallback_reason")


class TestYahooOhlcvMeta:
    def test_missing_ohlcv_meta_has_reason(self):
        yahoo = YahooDataFetcher(cache_ttl=1)
        with patch.object(yahoo, "_download_yfinance", return_value=(pd.DataFrame(), "empty")):
            with patch.object(yahoo, "_download_history", return_value=(pd.DataFrame(), "empty")):
                meta = yahoo.get_data_with_meta("AMD", "3mo", "1d")
        assert meta.dataframe.empty
        assert meta.reason
        assert "AMD" in meta.failure_message()

    def test_history_fallback_used_when_download_empty(self):
        yahoo = YahooDataFetcher(cache_ttl=1)
        df = _sample_df()
        with patch.object(yahoo, "_download_yfinance", return_value=(pd.DataFrame(), "empty")):
            with patch.object(yahoo, "_download_history", return_value=(df, None)):
                meta = yahoo.get_data_with_meta("NVDA", "3mo", "1d")
        assert not meta.dataframe.empty
        assert meta.source == "yahoo_history"


class TestMarketDataServiceWarnings:
    def test_missing_ohlcv_does_not_crash_and_warns(self):
        svc = MarketDataService(cache_ttl=1)
        empty_meta = OhlcvFetchMeta(
            ticker="PLTR",
            period="3mo",
            interval="1d",
            source="empty",
            reason="network blocked",
            attempts=["yahoo_download:3mo"],
        )
        with patch.object(svc._yahoo, "get_data_with_meta", return_value=empty_meta):
            with patch("src.data.multi_source_market_data.fetch_ohlcv_multi", return_value=(pd.DataFrame(), MagicMock(source="empty", source_attempts=[], missing_bars=True))):
                with patch.object(svc, "_fetch_live_quote", return_value=(None, None, None)):
                    snap = svc.fetch("PLTR")
        assert snap.ohlcv.empty
        assert snap.data_freshness == "missing"
        assert snap.ohlcv_failure_reason
        assert "PLTR" in snap.console_failure_line()

    def test_quote_available_without_ohlcv_noted(self):
        svc = MarketDataService(cache_ttl=1)
        empty_meta = OhlcvFetchMeta(ticker="AMD", period="3mo", interval="1d", reason="empty")
        with patch.object(svc._yahoo, "get_data_with_meta", return_value=empty_meta):
            with patch("src.data.multi_source_market_data.fetch_ohlcv_multi", return_value=(pd.DataFrame(), MagicMock(source="empty", source_attempts=[], missing_bars=True))):
                with patch("src.utils.market_session.effective_prefer_live", return_value=True):
                    with patch.object(
                        svc,
                        "_fetch_live_quote",
                        return_value=(150.0, "yahoo_fast_info", "2026-06-01T00:00:00+00:00"),
                    ):
                        snap = svc.fetch("AMD")
        assert snap.quote_available
        assert any("quote available" in w.lower() for w in snap.warnings)


class TestSystemHealthMarketDataFields:
    def test_health_report_includes_market_data_status(self, tmp_path):
        from src.app.system_health import REQUIRED_HEALTH_FIELDS, SystemHealthRunner

        runner = SystemHealthRunner(
            reports_dir=tmp_path,
            pytest_args=["tests/test_module_structure.py", "-q", "--tb=no"],
            live_data_probe=False,
            live_scan_smoke=False,
            data_fetch_probe=lambda: "ok",
        )
        report = runner.run_all()
        for field in (
            "polygon_status",
            "yahoo_quote_status",
            "yahoo_ohlcv_status",
            "fallback_status",
            "latest_successful_source",
        ):
            assert field in report
        for field in REQUIRED_HEALTH_FIELDS:
            assert field in report


class TestSecretsInOutput:
    def test_mask_secrets_in_error_url(self):
        raw = "Failed https://api.polygon.io/v2/aggs?apiKey=supersecretpolygonkey123"
        masked = mask_secrets(raw)
        assert "supersecretpolygonkey123" not in masked
        assert detect_secret_leak_in_text(raw) is not None
        assert detect_secret_leak_in_text(masked) is None

    def test_failure_line_format(self):
        line = format_data_failure_line(
            ticker="TSLA",
            ohlcv_source_attempted="yahoo_download:3mo",
            period="3mo",
            interval="1d",
            reason="empty",
            fallback_used="history:6mo",
            quote_available=False,
        )
        assert "TSLA" in line
        assert "period=3mo" in line
        assert "reason=empty" in line
