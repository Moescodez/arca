"""Final release build tests — help, daily, cache, validation-summary, release report."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.cli_help import format_help
from src.app.daily_workflow import format_daily_console, run_daily_workflow
from src.app.final_release_report import build_final_release_report, write_final_release_report
from src.backtest.validation_lab.validation_summary import build_validation_summary
from src.data_fetchers.ohlcv_cache import fetch_with_cache, list_cache_status, read_cache, write_cache


def _ohlcv(n: int = 100) -> pd.DataFrame:
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    close = 100 + np.cumsum(np.random.default_rng(1).normal(0.1, 1, n))
    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": np.full(n, 1_000_000),
        },
        index=idx,
    )


class TestHelp:
    def test_help_contains_major_commands(self):
        text = format_help()
        assert "backtest-research-board" in text
        assert "daily" in text
        assert "validation-summary" in text
        assert "final-release-report" in text
        assert "buy now" not in text.lower()


class TestDaily:
    def test_daily_mocked_no_notion_live(self):
        with patch("src.app.doctor.run_doctor", return_value={"overall_status": "PASS"}):
            with patch(
                "src.app.system_health.run_system_check",
                return_value={"overall_status": "PASS"},
            ):
                with patch("src.app.opportunity_scan.scan_opportunity_universe"):
                    with patch(
                        "src.opportunity.research_board_export.export_research_board_from_latest_watchlist",
                        return_value=(Path("/tmp/rb.csv"), Path("/tmp/w.json"), Path("/tmp/w.json")),
                    ):
                        with patch(
                            "src.app.research_session.write_research_session_report",
                            return_value=(Path("/tmp/s.md"), Path("/tmp/s.json"), {}),
                        ):
                            with patch(
                                "src.app.project_status.build_project_status_snapshot",
                                return_value={"safe_for_daily_research": True},
                            ):
                                result = run_daily_workflow(["daily", "--tickers", "AMD", "--no-notion"])
        assert result.get("notion_live_sync") is False
        out = format_daily_console(result)
        assert "manual research" in out.lower()


class TestOhlcvCache:
    def test_cache_write_and_read(self, tmp_path):
        with patch("src.data_fetchers.ohlcv_cache.CACHE_DIR", tmp_path):
            df = _ohlcv(90)
            write_cache("AMD", df, "1y")
            loaded, meta = read_cache("AMD", "1y")
            assert loaded is not None
            assert len(loaded) == 90
            assert meta.get("ticker") == "AMD"

    def test_backtest_uses_cache(self, tmp_path):
        with patch("src.data_fetchers.ohlcv_cache.CACHE_DIR", tmp_path):
            write_cache("TEST", _ohlcv(120), "3mo")
            df, info = fetch_with_cache("TEST", "3mo", prefer_cache=True)
            assert info.get("cache_hit") is True
            assert len(df) >= 80

    def test_missing_cache_safe(self):
        df, info = fetch_with_cache("ZZZZMISSING", "3mo", prefer_cache=True)
        assert df.empty or info.get("source") == "empty"


class TestValidationSummary:
    def test_handles_missing_reports(self):
        with patch("src.backtest.validation_lab.validation_summary.load_latest_backtest", return_value=None):
            with patch("src.backtest.validation_lab.validation_summary.find_latest_report", return_value=None):
                payload = build_validation_summary()
        assert payload.get("requires_human_approval") is True
        assert "buy now" not in json.dumps(payload).lower()


class TestFinalReleaseReport:
    def test_creates_md_json(self, tmp_path):
        with patch("src.app.final_release_report.REPORTS", tmp_path):
            with patch("src.app.final_release_report._pytest_result", return_value="546 passed"):
                paths = write_final_release_report()
        assert Path(paths["markdown"]).exists()
        assert Path(paths["json"]).exists()
        data = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
        assert data.get("release_name")
        assert "intentionally_not_built" in data
        text = Path(paths["markdown"]).read_text(encoding="utf-8").lower()
        assert "buy now" not in text
