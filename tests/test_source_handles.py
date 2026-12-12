"""Tests for source_handles (EXEC1E)."""

from __future__ import annotations

from pathlib import Path

from src.reports.source_handles import (
    build_source_handles,
    format_source_handles_console,
    redact_secrets,
)


class TestSourceHandles:
    def test_handles_generated(self, tmp_path):
        reports = tmp_path / "reports"
        reports.mkdir()
        (reports / "research_board_full_20260608_120000.json").write_text("{}", encoding="utf-8")
        (reports / "research_board_export_20260608_120000.csv").write_text("ticker\nAMD\n", encoding="utf-8")

        payload = build_source_handles(reports_dir=reports)
        handles = payload["handles"]
        assert handles["@ResearchBoardJSON"]
        assert handles["@ResearchBoardCSV"]
        assert "research_board_full" in handles["@ResearchBoardJSON"]

    def test_missing_files_handled(self, tmp_path):
        payload = build_source_handles(reports_dir=tmp_path / "empty")
        assert payload["missing_handles"]
        assert payload["handles"]["@ValidationLab"] is None

    def test_paths_relative_and_readable(self, tmp_path):
        reports = tmp_path / "reports"
        reports.mkdir()
        (reports / "research_session_20260608.md").write_text("# session", encoding="utf-8")
        payload = build_source_handles(reports_dir=reports)
        path = payload["handles"]["@ResearchSession"]
        assert path
        assert not Path(path).is_absolute() or "reports" in path

    def test_no_secrets(self):
        text = redact_secrets("token ntn_abc123secret and sk-live-xyz")
        assert "ntn_abc123secret" not in text
        assert "[REDACTED]" in text

    def test_console_format(self, tmp_path):
        payload = build_source_handles(reports_dir=tmp_path)
        text = format_source_handles_console(payload)
        assert "@ResearchBoardJSON" in text
