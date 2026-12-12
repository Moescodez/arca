"""Phase L3.3 — True compact default for scan-universe."""

from __future__ import annotations

import inspect
import os
import sys
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.daily_scan import DailyScanner
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.scoring import rank_opportunities


def _minimal_record(ticker: str = "AMD"):
    return {
        "ticker": ticker,
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Watchlist Candidates",
        "opportunity_rank": 1,
        "opportunity_score": 60.0,
        "company_evaluation_label": "Strong Foundation",
        "categories": ["Watchlist Candidates"],
    }


class TestPhaseL33Wiring:
    def test_opportunity_scan_passes_verbose_to_daily_scanner(self):
        from src.app import opportunity_scan

        src = inspect.getsource(opportunity_scan.OpportunityScanner.run)
        assert "verbose_console=self.verbose_console" in src
        init_src = inspect.getsource(opportunity_scan.OpportunityScanner.__init__)
        assert "verbose_console=self.verbose_console" in init_src

    def test_daily_scan_run_accepts_verbose_console(self):
        sig = inspect.signature(DailyScanner.run)
        assert "verbose_console" in sig.parameters


class TestPhaseL33ConsoleGating:
    @patch.object(DailyScanner, "_scan_pause_seconds", return_value=0)
    @patch("src.app.daily_scan.AccuracyLookup")
    @patch("src.app.daily_scan.is_ml_scan_enabled", return_value=False)
    def test_compact_universe_suppresses_ticker_blocks(
        self, _ml, mock_lookup_cls, _pause, capsys
    ):
        mock_lookup = MagicMock()
        mock_lookup.available = False
        mock_lookup_cls.from_reports_dir.return_value = mock_lookup

        scanner = DailyScanner(
            tickers=["AMD", "NVDA"],
            mode="universe:custom",
            verbose_console=False,
        )
        scanner.macro = MagicMock()
        scanner.macro.get_full_context.return_value = {"vix": 18}
        scanner.macro.get_trading_bias.return_value = "neutral"
        scanner.sentiment = MagicMock()
        scanner.sentiment.batch_sentiment.return_value = {}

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

        assert "[1/2]" not in out
        assert "[2/2]" not in out
        assert "★ RULES" not in out
        assert "📂" not in out
        assert "Scanning 2 tickers" in out

    @patch.object(DailyScanner, "_scan_pause_seconds", return_value=0)
    @patch("src.app.daily_scan.AccuracyLookup")
    @patch("src.app.daily_scan.is_ml_scan_enabled", return_value=False)
    def test_verbose_universe_shows_ticker_progress(
        self, _ml, mock_lookup_cls, _pause, capsys
    ):
        mock_lookup = MagicMock()
        mock_lookup.available = False
        mock_lookup_cls.from_reports_dir.return_value = mock_lookup

        scanner = DailyScanner(
            tickers=["AMD"],
            mode="universe:custom",
            verbose_console=True,
        )
        scanner.macro = MagicMock()
        scanner.macro.get_full_context.return_value = {"vix": 18}
        scanner.macro.get_trading_bias.return_value = "neutral"
        scanner.sentiment = MagicMock()
        scanner.sentiment.batch_sentiment.return_value = {}

        empty_snap = MagicMock()
        empty_snap.ohlcv = __import__("pandas").DataFrame()
        empty_snap.console_failure_line.return_value = "   ⚠️  AMD: no OHLCV"
        scanner.market_data = MagicMock()
        scanner.market_data.fetch.return_value = empty_snap
        scanner.decision_logger = MagicMock()
        scanner.decision_logger.journal_path = "/tmp/journal.jsonl"
        scanner.reporter = MagicMock()
        scanner.reporter.generate.return_value = "/tmp/report.xlsx"

        scanner.run(emit_legacy_summary=False, verbose_console=True)
        out = capsys.readouterr().out

        assert "[1/1]" in out
        assert "AMD" in out

    def test_compact_ranked_summary_and_category_index_still_present(self):
        ranked = rank_opportunities([_minimal_record()])
        payload = build_grouped_opportunities(ranked)
        text = format_grouped_console(payload, ranked=ranked, verbose=False)
        assert "RANKED RESEARCH BOARD SUMMARY" in text
        assert "CATEGORY INDEX" in text


class TestPhaseL33NoScoringChanges:
    def test_rank_opportunities_signature_unchanged(self):
        from src.opportunity import scoring

        sig = inspect.signature(scoring.rank_opportunities)
        assert "records" in sig.parameters
