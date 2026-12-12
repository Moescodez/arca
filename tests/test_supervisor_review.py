"""SUPERVISOR1 — supervisor review tests."""

from __future__ import annotations

from unittest.mock import patch

from src.supervisor.supervisor_review import run_supervisor_review, write_supervisor_review_report


def test_supervisor_reads_latest_reports(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr("src.supervisor.supervisor_review.REPORTS_DIR", reports)
    (reports / "readiness_report_latest.json").write_text(
        '{"readiness_label": "Usable", "overall_readiness": 72, "dashboard_usable": true}',
        encoding="utf-8",
    )

    with patch("src.supervisor.supervisor_review.build_supervisor_state", return_value={"project_name": "ThesisIQ", "system_usable_today": True, "top5_status": {}, "latest_blockers": [], "dashboard_readiness": {}, "next_recommended_action": {}}):
        with patch("src.supervisor.supervisor_review.get_git_info", return_value={"branch": "test", "commit": "abc", "dirty": False}):
            review = run_supervisor_review(latest=True)
    assert review.get("supervisor_verdict")
    assert review["reports"]["readiness"]["available"] is True


def test_missing_reports_handled_safely(tmp_path, monkeypatch):
    monkeypatch.setattr("src.supervisor.supervisor_review.REPORTS_DIR", tmp_path / "reports")
    (tmp_path / "reports").mkdir()
    payload = {
        "title": "test",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "supervisor_verdict": "needs_attention",
        "reports": {"readiness": {"available": False, "summary": "missing"}},
        "recommended_commands": [],
        "research_only_note": "research only",
    }
    paths = write_supervisor_review_report(payload)
    assert paths.get("json")
