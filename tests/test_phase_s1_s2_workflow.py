"""Phase S1/S2 — workflow and project-status commands."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.project_status import build_project_status_snapshot, run_project_status


class TestS1Workflow:
    def test_workflow_doc_exists(self):
        root = Path(__file__).resolve().parents[1]
        assert (root / "docs" / "daily_research_workflow.md").exists()

    def test_workflow_command_prints(self, capsys):
        import main

        old_argv = sys.argv
        try:
            sys.argv = ["main.py", "workflow"]
            main.run_workflow()
        finally:
            sys.argv = old_argv
        out = capsys.readouterr().out
        assert "system-check" in out
        assert "scan-universe custom" in out
        assert "import-quartr-notes" in out


class TestS2ProjectStatus:
    def test_project_status_runs(self, capsys):
        run_project_status()
        out = capsys.readouterr().out
        assert "PROJECT STATUS SNAPSHOT" in out

    def test_handles_missing_health_report(self):
        snap = build_project_status_snapshot()
        assert "safe_to_continue_building" in snap

    def test_handles_missing_export(self):
        snap = build_project_status_snapshot()
        assert "latest_research_board_export" in snap
