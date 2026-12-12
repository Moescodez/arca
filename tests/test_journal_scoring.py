"""Tests for 7-day validation journal scoring helper."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.learning.journal_scoring import (
    load_template,
    log_validation_entry,
    list_validation_entries,
)


@pytest.fixture
def journal_dir(tmp_path, monkeypatch):
    journal = tmp_path / "data" / "journal"
    journal.mkdir(parents=True)
    template = {
        "schema_version": "1",
        "baseline_fields": {"ticker": "string"},
        "outcome_fields": {"band_hit": "inside|outside|null"},
        "example": {},
    }
    (journal / "validation_template.json").write_text(json.dumps(template), encoding="utf-8")
    monkeypatch.setattr("src.learning.journal_scoring.JOURNAL_ROOT", journal)
    monkeypatch.setattr("src.learning.journal_scoring.TEMPLATE_PATH", journal / "validation_template.json")
    monkeypatch.setattr("src.learning.journal_scoring.VALIDATION_JSONL", journal / "validation_scores.jsonl")
    return journal


class TestJournalScoring:
    def test_load_template(self, journal_dir):
        tpl = load_template()
        assert tpl["schema_version"] == "1"
        assert "baseline_fields" in tpl

    def test_log_and_list_entry(self, journal_dir, monkeypatch):
        monkeypatch.setattr(
            "src.learning.journal_scoring._enrich_from_synthesis",
            lambda _t: {
                "thesis_summary": "Test thesis",
                "scenario_band_low_pct": -3.0,
                "scenario_band_high_pct": 4.0,
                "constructive_week_flag": True,
            },
        )
        entry = log_validation_entry("AMD", notes="kickoff")
        assert entry["ticker"] == "AMD"
        assert entry["thesis_summary"] == "Test thesis"
        assert entry["scenario_band_low_pct"] == -3.0
        assert entry["constructive_week_flag"] is True
        assert entry["research_only"] is True
        scores_path = journal_dir / "validation_scores.jsonl"
        assert scores_path.exists()

        rows = list_validation_entries(ticker="AMD")
        assert len(rows) == 1
        assert rows[0]["validation_id"] == entry["validation_id"]

    def test_manual_overrides(self, journal_dir, monkeypatch):
        monkeypatch.setattr("src.learning.journal_scoring._enrich_from_synthesis", lambda _t: {})
        entry = log_validation_entry(
            "PLTR",
            notes="manual",
            thesis_summary="Custom thesis",
            scenario_band_low_pct=-2.0,
            scenario_band_high_pct=3.0,
            constructive_week_flag=False,
        )
        assert entry["thesis_summary"] == "Custom thesis"
        assert entry["constructive_week_flag"] is False
