"""Tests for blocker report grouping."""

from __future__ import annotations

from src.app.blocker_report import _classify_reason, run_blocker_report


def test_classify_missing_target():
    assert _classify_reason("missing_target") == "missing_target"
    assert _classify_reason("target price missing — cannot calculate R/R") == "missing_target"


def test_classify_bad_risk():
    assert _classify_reason("BAD_RISK") == "BAD_RISK"


def test_blocker_report_groups():
    payload = run_blocker_report(latest=True)
    assert "blocker_groups" in payload
    assert payload.get("answer_summary")
    assert "buy" not in payload.get("answer_summary", "").lower()
    assert "sell" not in payload.get("answer_summary", "").lower()
