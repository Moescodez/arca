"""Tests for expanded FULL-CYCLE1 end-to-end pipeline."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.app.full_cycle import format_full_cycle_console, run_full_cycle


def _mock_scan():
    return {
        "journal_records": [{"ticker": "AMD", "full_cycle_id": "x", "full_cycle_enriched_at": "t", "risk_plan": {}}],
        "watchlist_path": "/tmp/w.json",
        "research_board_json_path": "/tmp/board.json",
        "research_board_csv_path": "/tmp/board.csv",
    }


class TestRunFullCycleExpanded:
    def test_full_cycle_safe_fast_mocked(self):
        argv = [
            "main.py",
            "full-cycle-run",
            "--tickers",
            "AMD",
            "--fast",
            "--skip-datafill",
            "--skip-tv",
            "--skip-research",
        ]
        patches = [
            patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}),
            patch("src.data.source_health_check.run_source_health_check", return_value={"overall_status": "PASS"}),
            patch("src.data.source_health_check.write_source_health_check", return_value={"json": "/tmp/sh.json"}),
            patch("src.app.opportunity_scan.scan_opportunity_universe", return_value=_mock_scan()),
            patch("src.research.build_risk_plans.build_risk_plans", return_value={"status": "ok", "tickers_processed": 1, "results": []}),
            patch("src.data.data_edge_verification.run_verify_data_edge", return_value={"DATA_EDGE_VERIFIED": "YES", "report_paths": {"json": "/tmp/edge.json"}}),
            patch("src.verification.evidence_report.run_evidence_report", return_value={"reports": [{}], "report_paths": {"json": "/tmp/ev.json"}}),
            patch(
                "src.analyst.analyst_execution_audit.write_analyst_execution_audit",
                return_value=("/tmp/a.md", "/tmp/a.json", MagicMock(analyst_pipeline_status="PASS")),
            ),
            patch(
                "src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest",
                return_value={"candidates": [], "blocked_candidates": [{"ticker": "AMD", "block_reasons": ["missing_target"]}]},
            ),
            patch("src.pro_dashboard.top5_dashboard.write_top5_dashboard", return_value={"md_path": "/tmp/top5.md", "json_path": "/tmp/top5.json"}),
            patch("src.pro_dashboard.market_summary.write_market_summary", return_value={"md_path": "/tmp/ms.md"}),
            patch("src.app.dashboard_audit.run_dashboard_audit", return_value={"pipeline_status": "WARNING", "report_paths": {"json": "/tmp/da.json"}}),
            patch("src.research.full_cycle_validator.run_full_cycle_validation", return_value={"pipeline_status": "WARNING", "report_paths": {"json": "/tmp/val.json"}}),
            patch("src.app.blocker_report.run_blocker_report", return_value={"answer_summary": "Top blockers: missing_target", "report_paths": {"json": "/tmp/br.json"}}),
            patch("src.app.research_session.write_research_session_report", return_value=("/tmp/rs.md", "/tmp/rs.json", {})),
            patch("src.app.full_cycle._write_full_cycle_report", return_value={"json": "/tmp/fc.json", "markdown": "/tmp/fc.md"}),
        ]
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], patches[15]:
            result = run_full_cycle(argv)

        assert result["pipeline_status"] in ("PASS", "WARNING")
        step_names = [s["step"] for s in result["steps"]]
        assert "system-check" in step_names
        assert "source-health-check" in step_names
        assert "build-risk-plans" in step_names
        assert "dashboard-audit" in step_names
        assert "blocker-report" in step_names

    def test_failed_step_does_not_crash_report(self):
        argv = ["main.py", "full-cycle-run", "--tickers", "AMD", "--fast", "--skip-datafill", "--skip-tv", "--skip-research"]
        with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}), patch(
            "src.data.source_health_check.run_source_health_check", return_value={"overall_status": "PASS"}
        ), patch("src.data.source_health_check.write_source_health_check", return_value={"json": "/tmp/sh.json"}), patch(
            "src.app.opportunity_scan.scan_opportunity_universe", side_effect=RuntimeError("scan failed")
        ), patch("src.app.full_cycle._write_full_cycle_report", return_value={"json": "/tmp/fc.json", "markdown": "/tmp/fc.md"}):
            result = run_full_cycle(argv)
        assert result["pipeline_status"] == "FAIL"
        assert result.get("report_paths")

    def test_console_no_buy_sell(self):
        result = {
            "full_cycle_id": "full_cycle_test",
            "pipeline_status": "WARNING",
            "tickers": ["AMD"],
            "steps": [{"step": "scan-universe", "status": "ok"}],
            "next_fixes": ["Review evidence gates"],
            "report_paths": {},
        }
        text = format_full_cycle_console(result).lower()
        assert " buy " not in text
        assert " sell " not in text
