"""Smoke tests for background research scheduler — non-blocking startup."""

from __future__ import annotations

import os
import time
from unittest.mock import patch

import pytest


class TestResearchScheduler:
    def test_module_imports(self):
        from src.research import research_scheduler as rs

        assert rs.get_scheduler_mode() in ("interval", "daily")
        assert "QQQ" in rs.get_scheduler_tickers()

    def test_scheduler_mode_env_override(self):
        from src.research.research_scheduler import get_scheduler_mode

        with patch.dict(os.environ, {"THESIQ_SCHEDULER_MODE": "daily"}, clear=False):
            assert get_scheduler_mode() == "daily"

    def test_start_disabled_is_non_blocking(self):
        from src.research.research_scheduler import (
            get_background_scheduler_status,
            start_background_scheduler,
            stop_background_scheduler,
        )

        with patch.dict(os.environ, {"THESIQ_SCHEDULER_ENABLED": "false"}, clear=False):
            started = start_background_scheduler()
            status = get_background_scheduler_status()

        assert started is False
        assert status["enabled"] is False
        assert status["thread_alive"] is False
        stop_background_scheduler()

    def test_start_enabled_returns_quickly(self):
        from src.research.research_scheduler import (
            get_background_scheduler_status,
            start_background_scheduler,
            stop_background_scheduler,
        )

        with patch.dict(os.environ, {"THESIQ_SCHEDULER_ENABLED": "true"}, clear=False):
            t0 = time.monotonic()
            started = start_background_scheduler()
            elapsed = time.monotonic() - t0
            status = get_background_scheduler_status()
            stop_background_scheduler()

        assert started is True
        assert elapsed < 2.0
        assert status["thread_alive"] is True

    def test_run_ticker_batch_isolates_failures(self):
        from src.research.research_scheduler import run_ticker_batch

        def _fake_run(ticker: str, **kwargs):
            if ticker == "BAD":
                raise RuntimeError("simulated failure")
            return {"ticker": ticker, "trend": "BULLISH", "path": f"/tmp/{ticker}"}

        with patch("src.research.ticker_orchestrator.run_ticker_research", side_effect=_fake_run):
            result = run_ticker_batch(tickers=["QQQ", "BAD", "SPY"])

        assert result["tickers_processed"] == 3
        assert result["tickers_ok"] == 2
        statuses = {r["ticker"]: r["status"] for r in result["results"]}
        assert statuses["QQQ"] == "ok"
        assert statuses["BAD"] == "error"
        assert statuses["SPY"] == "ok"

    def test_scheduler_ticker_delay_constant(self):
        from src.research.research_scheduler import SCHEDULER_TICKER_DELAY_SEC, run_ticker_batch

        assert SCHEDULER_TICKER_DELAY_SEC == 2.5

        with patch("src.research.ticker_orchestrator.run_ticker_research", return_value={"ticker": "QQQ"}):
            with patch("src.research.research_scheduler.time.sleep") as mock_sleep:
                run_ticker_batch(tickers=["QQQ", "SPY", "NVDA"])

        assert mock_sleep.call_count == 2
        mock_sleep.assert_called_with(SCHEDULER_TICKER_DELAY_SEC)

    def test_batch_stops_before_next_ticker_once_stop_is_requested(self):
        import threading

        from src.research.research_scheduler import run_ticker_batch

        stop = threading.Event()
        ran = []

        def _fake_run(ticker: str, **kwargs):
            ran.append(ticker)
            stop.set()
            return {"ticker": ticker}

        with patch("src.research.ticker_orchestrator.run_ticker_research", side_effect=_fake_run):
            with patch("src.research.research_scheduler.time.sleep"):
                result = run_ticker_batch(tickers=["QQQ", "SPY", "MSFT"], stop_event=stop)

        assert ran == ["QQQ"]
        assert result["tickers_processed"] == 1
        assert result["stopped_early"] is True

    def test_webhook_lifespan_does_not_block_import(self):
        from src.webhook_server import app

        assert app is not None
