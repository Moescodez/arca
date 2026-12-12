"""Batch watchlist backtest command."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from src.research.backtest_watchlist import (
    resolve_backtest_tickers,
    run_backtest_watchlist,
    write_backtest_watchlist_report,
)


@pytest.fixture
def universes_yaml(tmp_path, monkeypatch):
    cfg = tmp_path / "configs"
    cfg.mkdir()
    (cfg / "universes.yaml").write_text(
        """
universes:
  custom_watchlist:
    label: Custom
    tickers: [AMD, NVDA]
  core_watchlist:
    label: Core
    tickers: [PLTR]
batching:
  max_tickers_per_safe_scan: 25
  default_batch_size: 5
  delay_seconds_between_batches: 0
""",
        encoding="utf-8",
    )
    monkeypatch.setattr("src.research.ticker_data.ROOT", tmp_path)
    monkeypatch.setattr("src.research.backtest_watchlist.ROOT", tmp_path)
    return tmp_path


class TestBacktestWatchlist:
    def test_resolve_merges_universes(self, universes_yaml):
        tickers = resolve_backtest_tickers(universe_keys=["custom_watchlist", "core_watchlist"])
        assert tickers == ["AMD", "NVDA", "PLTR"]

    def test_run_skips_bad_data(self, universes_yaml, tmp_path):
        good = {"ticker": "AMD", "data_status": "OK", "analyst_reports": {}}
        with patch("src.app.ticker_terminal.load_ticker_record") as load:
            load.side_effect = lambda sym: None if sym == "NVDA" else good if sym == "AMD" else {"ticker": sym, "data_status": "BAD_DATA"}
            with patch(
                "src.data.datafill.refresh_pattern_backtests.refresh_pattern_backtests_for_ticker",
                return_value={"dependability_label": "PROMISING", "sample_size": 8},
            ):
                with patch(
                    "src.research.strategy_match_engine.evaluate_strategy_match",
                    return_value={"strategy_match_score": 60, "strategy_confidence": "MODERATE_MATCH"},
                ):
                    payload = run_backtest_watchlist(
                        universe_keys=["custom_watchlist"],
                        safe=True,
                    )
        statuses = {r["ticker"]: r["status"] for r in payload["results"]}
        assert statuses["AMD"] == "ok"
        assert statuses["NVDA"] == "skipped"
        assert payload["research_only"] is True

    def test_writes_latest_report(self, universes_yaml, tmp_path):
        reports = tmp_path / "reports"
        reports.mkdir()
        with patch("src.research.backtest_watchlist.REPORTS", reports):
            payload = {
                "title": "Test",
                "generated_at": "2026-01-01T00:00:00+00:00",
                "summary": "1/1 ok",
                "results": [{"ticker": "AMD", "status": "ok", "pattern_backtest": {}, "strategy_match": {}}],
            }
            paths = write_backtest_watchlist_report(payload)
            assert paths["latest"].endswith("backtest_watchlist_latest.json")
            assert (reports / "backtest_watchlist_latest.json").exists()
