"""Tests for full cycle handoff validator."""

from __future__ import annotations

from src.research.full_cycle_validator import validate_stage_fields, validate_handoffs


def test_scan_record_missing_fields():
    missing = validate_stage_fields("scan_record", {"ticker": "AMD"}, ticker="AMD")
    paths = {m["path"] for m in missing}
    assert "current_price" in paths or any("price" in p for p in paths)


def test_validate_handoffs_returns_list():
    handoffs = validate_handoffs(["AMD", "PLTR"], max_age_hours=9999)
    assert isinstance(handoffs, list)
    ids = {h["handoff"] for h in handoffs}
    assert "datafill_to_scan" in ids
    assert "evidence_to_top5" in ids


def test_ai_evaluation_contract_fields():
    ev = {
        "ticker": "PLTR",
        "evaluation_mode": "rules-only",
        "final_research_label": "Blocked",
        "can_be_promoted": False,
        "hard_gate_respected": True,
        "evidence_strengths": [],
        "evidence_weaknesses": ["x"],
        "missing_data": [],
        "manual_review_questions": [],
        "guardrail_warnings": [],
    }
    missing = validate_stage_fields("ai_evaluation", ev, ticker="PLTR")
    assert missing == []
