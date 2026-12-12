"""Tests for PR-READY1 documentation and build report."""

from __future__ import annotations

from pathlib import Path

from src.app.pr_ready_report import run_pr_ready_report, write_pr_ready_report

ROOT = Path(__file__).resolve().parents[1]


def test_demo_workflow_doc_exists():
    assert (ROOT / "docs" / "demo_workflow.md").exists()


def test_changelog_exists():
    assert (ROOT / "CHANGELOG.md").exists()
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "FULL-CYCLE1" in text
    assert "JOURNAL1" in text


def test_readme_mentions_full_cycle():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "full-cycle-run" in readme
    assert "demo_workflow.md" in readme


def test_pr_ready_report_writes_files(tmp_path, monkeypatch):
    monkeypatch.setattr("src.app.pr_ready_report.REPORTS", tmp_path)
    payload = {"title": "test", "generated_at": "2026-06-09T00:00:00+00:00", "branch": "test"}
    paths = write_pr_ready_report(payload)
    assert Path(paths["json"]).exists()
    assert Path(paths["markdown"]).exists()


def test_run_pr_ready_report_includes_docs():
    result = run_pr_ready_report(test_count=0)
    assert result.get("docs_present")
    assert all(result["docs_present"].values())
