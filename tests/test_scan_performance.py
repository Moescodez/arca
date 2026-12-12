"""Scan performance: quick system-check, --no-news, timeouts, timing."""

from __future__ import annotations

import inspect
import os
import sys
import time
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.catalyst_quartr_blueprint import CATALYST_QUARTR_CATEGORY_WEIGHTS
from configs.scan_performance import DEFAULT_SCAN_OHLCV_PERIOD, FAST_SCAN_OHLCV_PERIOD
from src.processors.indicators import IndicatorEngine
from src.app.daily_scan import DailyScanner
from src.app.opportunity_scan import scan_opportunity_universe
from src.journal.sentiment_fields import enrich_record_sentiment
from src.opportunity.scoring import rank_opportunities
from src.processors.sentiment_analyzer import SentimentAnalyzer
from src.strategy.catalyst_quartr_analyst import build_catalyst_quartr_analyst_report
from src.app.system_health import SystemHealthRunner
from src.utils.time_bounded import call_with_timeout


class TestTimeBounded:
    def test_call_with_timeout_returns_default(self):
        def slow():
            time.sleep(2.0)
            return "ok"

        out = call_with_timeout(slow, 0.2, default="timeout")
        assert out == "timeout"

    def test_call_with_timeout_returns_value(self):
        assert call_with_timeout(lambda: 42, 2.0, default=None) == 42


class TestNoNews:
    def test_batch_sentiment_skip_news_no_http(self):
        analyzer = SentimentAnalyzer()
        with patch.object(analyzer, "get_combined_sentiment") as mock_get, patch.object(
            analyzer, "get_news_sentiment"
        ) as mock_finnhub, patch.object(analyzer, "get_newsapi_sentiment") as mock_newsapi:
            out = analyzer.batch_sentiment(["PLTR", "AMD"], skip_news=True)
            mock_get.assert_not_called()
            mock_finnhub.assert_not_called()
            mock_newsapi.assert_not_called()
        assert set(out.keys()) == {"PLTR", "AMD"}
        assert all(r.get("data_status") == "skipped" for r in out.values())
        assert all("no-news" in (r.get("notes") or "").lower() for r in out.values())

    def test_enrich_record_sentiment_marks_skipped(self):
        analyzer = SentimentAnalyzer()
        skipped = analyzer._skipped_sentiment("PLTR")
        record = {"ticker": "PLTR", "data_sources": {}}
        updates = enrich_record_sentiment(record, skipped)
        assert updates["sentiment_data_status"] == "skipped"
        assert updates["data_sources"]["news"] == "skipped"
        assert updates["data_integrations"]["sentiment"] == "skipped"

    def test_catalyst_analyst_handles_missing_news(self):
        analyzer = SentimentAnalyzer()
        skipped = analyzer._skipped_sentiment("AMD")
        record = {
            "ticker": "AMD",
            "setup_label": "B",
            "trade_bias": "long",
            "data_status": "OK",
            "risk_status": "OK",
            "catalyst_type": "sector momentum",
            "move_quality": "Sector-Driven Move",
            "catalyst_score": 55.0,
            "data_sources": {"news": "skipped"},
            "data_integrations": {"sentiment": "skipped", "quartr_research": "missing"},
        }
        record.update(enrich_record_sentiment(record, skipped))
        ranked = rank_opportunities([record])
        desk = build_catalyst_quartr_analyst_report(ranked[0])
        assert desk["category_scores"].get("news_catalyst") is None
        assert any("news" in m.lower() for m in desk.get("missing_catalyst_inputs") or [])

    @patch("src.app.opportunity_scan.OpportunityScanner")
    def test_scan_universe_skip_news_produces_records(self, mock_scanner_cls):
        mock_scanner_cls.return_value.run.return_value = {
            "journal_records": [{"ticker": "PLTR", "sentiment_data_status": "skipped"}],
        }
        result = scan_opportunity_universe(
            "custom",
            custom_tickers=["PLTR"],
            skip_news=True,
        )
        mock_scanner_cls.assert_called_once()
        assert mock_scanner_cls.call_args.kwargs["skip_news"] is True
        assert len(result.get("journal_records") or []) == 1

    @patch.object(DailyScanner, "_scan_pause_seconds", return_value=0)
    @patch("src.app.daily_scan.AccuracyLookup")
    @patch("src.app.daily_scan.is_ml_scan_enabled", return_value=False)
    def test_compact_console_skip_news_message(self, _ml, mock_lookup_cls, _pause, capsys):
        mock_lookup = MagicMock()
        mock_lookup.available = False
        mock_lookup_cls.from_reports_dir.return_value = mock_lookup

        scanner = DailyScanner(
            tickers=["AMD", "NVDA"],
            mode="universe:custom",
            verbose_console=False,
            skip_news=True,
        )
        scanner.macro = MagicMock()
        scanner.macro.get_full_context.return_value = {"vix": 18}
        scanner.macro.get_trading_bias.return_value = "neutral"
        scanner.sentiment = MagicMock()
        scanner.sentiment.batch_sentiment.return_value = {
            "AMD": SentimentAnalyzer()._skipped_sentiment("AMD"),
            "NVDA": SentimentAnalyzer()._skipped_sentiment("NVDA"),
        }

        empty_snap = MagicMock()
        empty_snap.ohlcv = __import__("pandas").DataFrame()
        empty_snap.console_failure_line.return_value = "   ⚠️  AMD: no OHLCV"
        scanner.market_data = MagicMock()
        scanner.market_data.fetch.return_value = empty_snap
        scanner.decision_logger = MagicMock()
        scanner.decision_logger.journal_path = "/tmp/journal.jsonl"
        scanner.reporter = MagicMock()
        scanner.reporter.generate.return_value = "/tmp/report.xlsx"

        scanner.run(emit_legacy_summary=False, verbose_console=False)
        out = capsys.readouterr().out
        assert "News/sentiment skipped (--no-news)" in out
        assert "Scanning 2 tickers" in out
        assert "[1/2]" not in out

    def test_cli_passes_skip_news_flag(self):
        import main

        src = inspect.getsource(main.run_scan_universe)
        assert "skip_news=_parse_no_news_flag()" in src
        assert "_parse_no_news_flag" in src

    def test_scan_opportunity_universe_accepts_skip_news(self):
        sig = inspect.signature(scan_opportunity_universe)
        assert "skip_news" in sig.parameters

    def test_no_blueprint_weight_changes(self):
        assert sum(int(c["weight"]) for c in CATALYST_QUARTR_CATEGORY_WEIGHTS) == 100
        news_cat = next(c for c in CATALYST_QUARTR_CATEGORY_WEIGHTS if c["key"] == "news_catalyst")
        assert news_cat["weight"] == 7


class TestQuickSystemCheck:
    def test_quick_mode_skips_heavy_checks(self, tmp_path):
        runner = SystemHealthRunner(
            reports_dir=tmp_path,
            quick=True,
            live_data_probe=False,
            live_scan_smoke=False,
            run_unit_tests=False,
        )
        report = runner.run_all()
        names = {c.name for c in runner.checks}
        assert "import_checks" in names
        assert "quick_opportunity_scan" in names
        assert "unit_tests" not in names
        assert "live_custom_scan_smoke" not in names
        assert "custom_universe_scan" not in names
        assert report.get("quick_mode") is True


class TestFastScanOhlcvPeriod:
    """Fast scan must fetch enough bars for IndicatorEngine (len >= 50)."""

    def test_fast_period_not_shorter_than_indicator_minimum(self):
        # Yahoo 3mo daily ≈ 63 bars; 1mo ≈ 22 — too short and breaks grading.
        assert FAST_SCAN_OHLCV_PERIOD == "3mo"
        assert DEFAULT_SCAN_OHLCV_PERIOD == "3mo"

    def test_indicator_engine_minimum_bar_count(self):
        import pandas as pd

        short = pd.DataFrame({"Close": [1.0] * 30, "High": [1.0] * 30, "Low": [1.0] * 30})
        snap = IndicatorEngine().calculate(short, "TEST")
        assert snap.date == "N/A"
        assert snap.price == 0


class TestScanTimingModule:
    def test_timer_prints_sections(self, capsys):
        from src.app.scan_timing import ScanSectionTimer

        t = ScanSectionTimer(enabled=True)
        t.start("market data fetch")
        t.finish("market data fetch")
        out = capsys.readouterr().out
        assert "market data fetch started" in out
        assert "market data fetch finished" in out
