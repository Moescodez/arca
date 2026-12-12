"""Tests for run-research-pipeline (EXEC1B)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src.app.run_research_pipeline import format_pipeline_console, run_research_pipeline


class TestRunResearchPipeline:
    def test_pipeline_runs_mocked_steps(self):
        argv = [
            "main.py",
            "run-research-pipeline",
            "--tickers",
            "AMD",
            "--fast",
            "--dry-run",
        ]
        with patch("src.app.system_health.run_system_check") as mock_health, patch(
            "src.app.opportunity_scan.scan_opportunity_universe"
        ) as mock_scan, patch(
            "src.opportunity.research_board_export.export_research_board_from_latest_watchlist"
        ) as mock_export, patch(
            "src.analyst.analyst_execution_audit.write_analyst_execution_audit"
        ) as mock_audit, patch(
            "src.app.research_session.write_research_session_report"
        ) as mock_session, patch(
            "src.integrations.notion_research_board_sync.sync_research_board_csv"
        ) as mock_sync, patch(
            "src.integrations.notion_research_board_sync.find_latest_research_board_csv"
        ) as mock_csv:
            mock_health.return_value = {"overall_status": "PASS"}
            mock_scan.return_value = {"watchlist_path": "/tmp/w.json"}
            mock_export.return_value = ("/tmp/board.csv", "/tmp/w.json", "/tmp/board.json")
            mock_audit.return_value = ("/tmp/audit.md", "/tmp/audit.json", MagicMock(analyst_pipeline_status="PASS"))
            mock_session.return_value = ("/tmp/session.md", "/tmp/session.json", {})
            mock_csv.return_value = MagicMock(exists=lambda: True)
            mock_sync.return_value = MagicMock(failed=0, to_dict=lambda: {})

            result = run_research_pipeline(argv)

        assert result["scan_status"] == "PASS"
        assert result["export_status"] == "PASS"
        assert result["audit_status"] == "PASS"
        assert mock_audit.called
        assert result["notion_live_sync"] is False

    def test_stops_on_scan_fail(self):
        argv = ["main.py", "run-research-pipeline", "--tickers", "AMD", "--fast"]
        with patch("src.app.system_health.run_system_check") as mock_health, patch(
            "src.app.opportunity_scan.scan_opportunity_universe"
        ) as mock_scan:
            mock_health.return_value = {"overall_status": "PASS"}
            mock_scan.return_value = {"error": "scan failed"}

            result = run_research_pipeline(argv)

        assert result["scan_status"] == "FAIL"
        assert result["pipeline_status"] == "FAIL"
        step_names = [s["step"] for s in result["steps"]]
        assert "export-research-board" not in step_names

    def test_no_live_notion_sync_by_default(self):
        argv = ["main.py", "run-research-pipeline", "--tickers", "AMD", "--fast"]
        with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}), patch(
            "src.app.opportunity_scan.scan_opportunity_universe",
            return_value={},
        ), patch(
            "src.opportunity.research_board_export.export_research_board_from_latest_watchlist",
            return_value=("/c.csv", "/w.json", "/b.json"),
        ), patch(
            "src.analyst.analyst_execution_audit.write_analyst_execution_audit",
            return_value=("/a.md", "/a.json", MagicMock(analyst_pipeline_status="PASS")),
        ), patch(
            "src.app.research_session.write_research_session_report",
            return_value=("/s.md", "/s.json", {}),
        ), patch("src.integrations.notion_research_board_sync.sync_research_board_csv") as mock_sync:
            run_research_pipeline(argv)
            mock_sync.assert_not_called()

    def test_no_trade_language_in_console(self):
        result = {
            "tickers": ["AMD"],
            "pipeline_status": "PASS",
            "scan_status": "PASS",
            "export_status": "PASS",
            "audit_status": "PASS",
            "notion_sync_status": "skipped",
            "steps": [{"step": "scan", "status": "ok"}],
            "next_manual_steps": ["Review research session for manual validation."],
        }
        text = format_pipeline_console(result)
        assert "buy now" not in text.lower()
        assert "sell now" not in text.lower()
