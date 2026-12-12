"""Tests for PD1H professional research run."""

from unittest.mock import MagicMock, patch

from src.app.professional_research_run import format_professional_run_console, run_professional_research_run


def test_pipeline_stops_if_scan_fails():
    with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}):
        with patch("src.app.opportunity_scan.scan_opportunity_universe", side_effect=RuntimeError("scan fail")):
            result = run_professional_research_run(["professional-research-run", "--tickers", "AMD", "--fast"])
    assert result["pipeline_status"] == "FAIL"
    assert result["scan_status"] == "error"


def test_no_live_notion_by_default():
    with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}):
        with patch("src.app.opportunity_scan.scan_opportunity_universe"):
            with patch(
                "src.opportunity.research_board_export.export_research_board_from_latest_watchlist",
                return_value=("a.csv", "w.json", "b.json"),
            ):
                with patch("src.analyst.analyst_execution_audit.write_analyst_execution_audit") as mock_audit:
                    mock_audit.return_value = ("a.md", "a.json", MagicMock(analyst_pipeline_status="PASS"))
                    with patch("src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest", return_value={}):
                        with patch("src.pro_dashboard.top5_dashboard.write_top5_dashboard", return_value={"md_path": "t.md"}):
                            with patch("src.pro_dashboard.market_summary.write_market_summary", return_value={"md_path": "m.md"}):
                                with patch("src.pro_dashboard.research_dossiers.build_research_dossiers_from_latest", return_value={"total": 1}):
                                    with patch("src.integrations.notion_research_board_sync.find_latest_research_board_csv", return_value=None):
                                        result = run_professional_research_run(["professional-research-run", "--tickers", "AMD", "--fast"])
    assert result.get("notion_live_sync") is False


def test_analyst_audit_warning_does_not_error():
    with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}):
        with patch("src.app.opportunity_scan.scan_opportunity_universe"):
            with patch(
                "src.opportunity.research_board_export.export_research_board_from_latest_watchlist",
                return_value=("a.csv", "w.json", "b.json"),
            ):
                audit_mock = MagicMock(analyst_pipeline_status="WARNING")
                with patch(
                    "src.analyst.analyst_execution_audit.write_analyst_execution_audit",
                    return_value=("a.md", "a.json", audit_mock),
                ):
                    with patch("src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest", return_value={}):
                        with patch("src.pro_dashboard.top5_dashboard.write_top5_dashboard", return_value={"md_path": "t.md"}):
                            with patch("src.pro_dashboard.market_summary.write_market_summary", return_value={"md_path": "m.md"}):
                                with patch("src.pro_dashboard.research_dossiers.build_research_dossiers_from_latest", return_value={"total": 1}):
                                    with patch("src.integrations.notion_research_board_sync.find_latest_research_board_csv", return_value=None):
                                        result = run_professional_research_run(
                                            ["professional-research-run", "--tickers", "AMD", "--fast"]
                                        )
    audit_steps = [s for s in result["steps"] if s["step"] == "analyst-audit"]
    assert audit_steps[0]["status"] in ("ok", "warn")
    assert result["pipeline_status"] in ("PASS", "WARNING")


def test_no_trade_language_in_output():
    result = {"pipeline_status": "PASS", "report_paths": {}, "steps": []}
    text = format_professional_run_console(result).lower()
    assert "buy now" not in text
    assert "research only" in text
