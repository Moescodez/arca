"""Phase J — Manual Quartr research notes import and scan attachment."""

import os
import sys
from pathlib import Path

from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.scoring import rank_opportunities
from src.strategy.quartr_research import (
    enrich_quartr_research,
    format_quartr_summary_console,
    get_latest_quartr_note,
    import_quartr_csv,
    merge_notes_into_store,
    validate_quartr_row,
)


@pytest.fixture()
def quartr_store(tmp_path, monkeypatch):
    notes_dir = tmp_path / "quartr_notes"
    notes_dir.mkdir(parents=True)
    store_file = notes_dir / "research_store.json"
    monkeypatch.setattr("configs.quartr_research.QUARTR_NOTES_DIR", notes_dir)
    monkeypatch.setattr("configs.quartr_research.QUARTR_STORE_FILE", store_file)
    monkeypatch.setattr("src.strategy.quartr_research.QUARTR_NOTES_DIR", notes_dir)
    monkeypatch.setattr("src.strategy.quartr_research.QUARTR_STORE_FILE", store_file)
    return notes_dir


def _sample_csv(tmp_path: Path, extra_row: str = "") -> Path:
    path = tmp_path / "notes.csv"
    header = (
        "ticker,quarter,earnings_date,revenue_comment,margin_comment,guidance_comment,"
        "management_tone,management_tone_label,earnings_quality_label,key_risks,"
        "key_opportunities,analyst_questions_summary,bullish_points,bearish_points,"
        "transcript_confidence\n"
    )
    rows = (
        "PLTR,2026Q1,2026-05-05,Beat on government and commercial,Margin improved,"
        "Raised FY outlook,Confident,Bullish,Strong,Concentration risk,US gov wins,"
        "AI platform adoption,Strong AIP growth,Valuation,high\n"
    )
    path.write_text(header + rows + extra_row, encoding="utf-8")
    return path


class TestPhaseJQuartrImport:
    def test_valid_import(self, tmp_path, quartr_store):
        csv_path = _sample_csv(tmp_path)
        notes, invalid = import_quartr_csv(csv_path)
        assert len(notes) == 1
        assert invalid == []
        assert notes[0]["ticker"] == "PLTR"
        assert notes[0]["management_tone_label"] == "Bullish"
        assert notes[0]["source"] == "quartr_manual"

    def test_invalid_row_reported(self, tmp_path, quartr_store):
        csv_path = _sample_csv(tmp_path, ",,bad-date,x,,,,,,,,,,,\n")
        notes, invalid = import_quartr_csv(csv_path)
        assert len(notes) == 1
        assert len(invalid) >= 1

    def test_merge_and_summary_command(self, tmp_path, quartr_store):
        csv_path = _sample_csv(tmp_path)
        notes, _ = import_quartr_csv(csv_path)
        merge_notes_into_store(notes)
        assert get_latest_quartr_note("PLTR") is not None
        text = format_quartr_summary_console("PLTR")
        assert "PLTR" in text
        assert "Bullish" in text

    def test_missing_notes_does_not_crash(self, quartr_store):
        with patch("src.earnings_intelligence.merge.fetch_manual_note", return_value=None), patch(
            "src.earnings_intelligence.merge.fetch_sec_context",
            return_value={"available": False},
        ), patch(
            "src.earnings_intelligence.merge.fetch_finnhub_earnings",
            return_value={"available": False},
        ), patch(
            "src.earnings_intelligence.merge.fetch_finnhub_news",
            return_value={"available": False, "headlines": []},
        ), patch(
            "src.earnings_intelligence.merge.fetch_fundamentals_context",
            return_value={"available": False},
        ), patch("src.earnings_intelligence.engine.write_cache"):
            out = enrich_quartr_research({"ticker": "ZZZZ"})
        assert out["quartr_summary_available"] is False
        assert out["quartr_research_summary"] is None

    def test_notes_attach_to_ranked_json(self, tmp_path, quartr_store):
        csv_path = _sample_csv(tmp_path)
        notes, _ = import_quartr_csv(csv_path)
        merge_notes_into_store(notes)

        rec = {
            "ticker": "PLTR",
            "setup_label": "B",
            "trade_bias": "long",
            "data_status": "OK",
            "risk_status": "OK",
            "trade_allowed": False,
            "opportunity_score": 50,
            "trade_ready_score": 50,
            "watchlist_score": 55,
            "options_opportunity_score": 40,
        }
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "src.strategy.company_evaluation.fetch_merged_fundamentals",
                lambda t: {"available": False},
            )
            mp.setattr(
                "src.strategy.catalyst_intelligence.fetch_earnings_context",
                lambda t: {"available": False, "source": "missing"},
            )
            mp.setattr(
                "src.strategy.catalyst_intelligence._fetch_ohlcv",
                lambda t: __import__("pandas").DataFrame(),
            )
            ranked = rank_opportunities([rec])

        row = ranked[0]
        assert row["quartr_summary_available"] is True
        assert row["management_tone_label"] == "Bullish"
        assert row["earnings_quality_label"] == "Strong"
        assert "quartr_research_summary" in row
        assert row["data_integrations"].get("quartr_research") == "available"

    def test_validate_row_requires_ticker(self):
        note, bad = validate_quartr_row({"ticker": ""}, 2)
        assert note is None
        assert bad is not None
