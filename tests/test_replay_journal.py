"""Phase 13 — TradingView Market Replay backtest journal tests."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.journal.replay_journal import (
    REPLAY_JOURNAL_FIELDS,
    SOURCE_TRADINGVIEW_REPLAY,
    import_replay_csv,
    summarize_replay_entries,
    format_replay_summary,
    validate_replay_row,
)


VALID_ROW = {
    "ticker": "SOXL",
    "replay_date": "2026-06-01",
    "market_date": "2026-05-28",
    "timeframe": "15m",
    "market_phase": "accumulation",
    "trend_direction": "bullish",
    "pattern_name": "Bull Flag",
    "pattern_direction": "bullish",
    "indicators_present": "ema_20,vwap,rsi",
    "entry_trigger": "breakout_above_flag_high",
    "entry_price": "228.50",
    "stop_price": "224.00",
    "target_price": "236.00",
    "exit_price": "235.80",
    "outcome": "win",
    "rr_planned": "1.67",
    "rr_realized": "1.62",
    "max_favorable_move": "8.20",
    "max_adverse_move": "1.10",
    "time_to_target": "45m",
    "false_breakout": "false",
    "notes": "Clean flag retest",
    "screenshot_path_or_url": "screenshots/soxl.png",
    "source": SOURCE_TRADINGVIEW_REPLAY,
}


def _write_csv(rows, path: Path):
    import csv

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REPLAY_JOURNAL_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


class TestReplayJournal:
    def test_valid_row_parses(self):
        entry, err = validate_replay_row(VALID_ROW, row_number=2)
        assert err is None
        assert entry is not None
        assert entry.ticker == "SOXL"
        assert entry.outcome == "win"
        assert entry.indicators_present == ["ema_20", "vwap", "rsi"]
        assert entry.source == SOURCE_TRADINGVIEW_REPLAY

    def test_invalid_outcome_rejected(self):
        bad = dict(VALID_ROW, outcome="maybe")
        entry, err = validate_replay_row(bad, row_number=3)
        assert entry is None
        assert err is not None
        assert "outcome" in err.message

    def test_invalid_price_rejected(self):
        bad = dict(VALID_ROW, entry_price="-1")
        entry, err = validate_replay_row(bad, row_number=3)
        assert entry is None
        assert "entry_price" in err.message

    def test_missing_ticker_rejected(self):
        bad = dict(VALID_ROW, ticker="")
        entry, err = validate_replay_row(bad, row_number=3)
        assert entry is None
        assert "ticker" in err.message

    def test_import_csv_valid_and_invalid_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "replay.csv"
            invalid = dict(VALID_ROW, outcome="bad")
            win2 = dict(VALID_ROW, ticker="AMD", outcome="loss", pattern_name="Double Top")
            _write_csv([VALID_ROW, invalid, win2], path)
            entries, errors = import_replay_csv(path)
            assert len(entries) == 2
            assert len(errors) == 1
            assert errors[0].row_number == 3

    def test_summary_counts_patterns_indicators_timeframes(self):
        entry1, _ = validate_replay_row(VALID_ROW, row_number=2)
        loss_row = dict(VALID_ROW, ticker="AMD", outcome="loss", pattern_name="Double Top", timeframe="5m")
        entry2, _ = validate_replay_row(loss_row, row_number=3)
        report = summarize_replay_entries([entry1, entry2])
        assert report.valid_entries == 2
        assert report.outcomes["win"] == 1
        assert report.outcomes["loss"] == 1
        assert "Bull Flag" in report.by_pattern
        assert "15m" in report.by_timeframe
        assert "ema_20" in report.by_indicator
        assert report.average_rr_planned == pytest.approx(1.67)
        assert len(report.top_failing_setups) >= 1

    def test_format_summary_answers_accuracy_questions(self):
        entry, _ = validate_replay_row(VALID_ROW, row_number=2)
        report = summarize_replay_entries([entry])
        text = format_replay_summary(report)
        assert "TRADINGVIEW REPLAY ACCURACY SUMMARY" in text
        assert "Best patterns" in text
        assert "Best timeframes" in text
        assert "Indicators in winning setups" in text
        assert "Average R/R" in text

    def test_template_csv_exists_and_imports(self):
        template = Path(__file__).resolve().parents[1] / "templates" / "tradingview_replay_journal_template.csv"
        assert template.exists()
        entries, invalid = import_replay_csv(template)
        assert len(entries) >= 1
        assert len(invalid) == 0
