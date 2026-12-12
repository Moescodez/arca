"""Tests for JOURNAL1 outcome journal."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from src.research.outcome_journal import (
    create_from_ai_evaluation,
    create_manual,
    list_entries,
)


@pytest.fixture
def journal_tmp(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    journal = root / "data" / "journal"
    journal.mkdir(parents=True)
    reports = root / "reports"
    reports.mkdir()
    monkeypatch.setattr("src.research.outcome_journal.JOURNAL_ROOT", journal)
    monkeypatch.setattr("src.research.outcome_journal.JOURNAL_JSONL", journal / "research_journal.jsonl")
    monkeypatch.setattr("src.research.outcome_journal.REPORTS", reports)
    monkeypatch.setattr("src.research.outcome_journal.ROOT", root)
    return journal


def test_manual_journal_entry(journal_tmp):
    result = create_manual("PLTR", research_type="Manual Thesis", note="Research thesis here")
    entry = result["entry"]
    assert entry["ticker"] == "PLTR"
    assert entry["status"] == "open"
    assert "buy" not in json.dumps(entry).lower()
    assert "sell" not in json.dumps(entry).lower()
    assert (journal_tmp / "research_journal.jsonl").exists()


def test_create_from_ai_evaluation(journal_tmp):
    ai = {
        "ticker": "PLTR",
        "final_research_label": "Blocked",
        "summary": "Rules-only review",
        "manual_review_questions": ["Check target"],
        "guardrail_warnings": [],
    }
    packet = {
        "company_profile": {"current_price": 25.0},
        "automatic_evidence": {"risk_plan": {"target_price": 30.0, "invalidation_price": 22.0}},
        "thesis_draft": {"thesis_summary": "Test thesis"},
        "hard_gate_status": {"blocked": True},
        "blocked_reasons": ["missing_rr"],
    }
    with patch("src.research.ai_research_evaluator.load_ai_evaluation", return_value=ai), patch(
        "src.research.research_packet.load_llm_research_packet", return_value=packet
    ):
        result = create_from_ai_evaluation("PLTR")
    assert result["entry"]["research_type"] == "AI Evaluation"
    assert result["entry"]["ai_label"] == "Blocked"


def test_list_open_entries(journal_tmp):
    create_manual("AMD", note="a")
    create_manual("NVDA", note="b")
    assert len(list_entries(open_only=False)) == 2
    assert len(list_entries(open_only=True)) == 2


def test_missing_target_handled(journal_tmp):
    result = create_manual("TEST", note="no levels")
    assert result["entry"].get("target_price") is None
