"""DEMO-WORKFLOW1 — demo workflow CLI tests."""

from __future__ import annotations

from unittest.mock import patch

from src.app.demo_workflow import (
    DEFAULT_DEMO_TICKERS,
    format_demo_workflow_console,
    run_demo_workflow,
    write_demo_workflow_report,
)


def _mock_step_returns():
    return {
        "system-check-quick": {"checks": [{"status": "PASS"}, {"status": "PASS"}]},
        "source-health": {"overall_status": "OK", "providers": []},
        "board": {"rows": [{"ticker": "PLTR"}], "top5_candidates": []},
        "risk-report": {
            "promotable_count": 0,
            "watchlist_count": 5,
            "no_valid_plan_count": 0,
            "summary": "0 promotable · 5 watchlist/diagnostic · 0 no valid plan",
            "results": [{"ticker": "PLTR", "risk_plan_type": "watchlist_only", "estimated_rr": 2.0}],
        },
        "ai-batch": {
            "results": [{"ticker": "PLTR", "final_research_label": "Watchlist Only", "can_be_promoted": False}]
        },
        "supervisor": {
            "title": "ThesisIQ Supervisor Daily",
            "steps": [{"step": "system-check", "status": "ok"}],
            "action_plan": {"do_now": [{"title": "Review blockers"}], "later": [{"title": "Pattern backtests"}]},
        },
        "ship": {"ship_label": "Stabilize Now", "app_runnable": True, "postpone": ["Broker execution"]},
        "dashboard": {"pipeline_status": "PASS", "board_checks": [], "route_checks": [{"route": "/research", "status": "ok"}]},
        "blockers": {"blocker_groups": [{"group": "weak_structure", "count": 3}], "answer_summary": "Top blockers: weak_structure"},
    }


class TestDemoWorkflow:
    def test_writes_report(self, tmp_path):
        payload = {
            "title": "Demo",
            "generated_at": "2026-06-15T00:00:00+00:00",
            "tickers": DEFAULT_DEMO_TICKERS,
            "ticker_summary": [],
            "workflow_steps": [],
        }
        with patch("src.app.demo_workflow.REPORTS", tmp_path):
            paths = write_demo_workflow_report(payload)
        assert paths["json"].endswith(".json")
        assert paths["markdown"].endswith(".md")

    def test_run_demo_workflow_safe_mocked(self, tmp_path):
        mocks = _mock_step_returns()

        def fake_ticker_table(symbols, ai_batch, risk_report):
            return [{"ticker": s, "top5_qualified": False} for s in symbols]

        def fake_top5(symbols):
            return {"qualified_count": 0, "defensive_mode": True, "why_empty": {"message": "defensive"}}

        with patch("src.app.demo_workflow.REPORTS", tmp_path):
            with patch("src.app.demo_workflow._run_system_check_quick", return_value=mocks["system-check-quick"]):
                with patch("src.app.demo_workflow._run_source_health", return_value=mocks["source-health"]):
                    with patch("src.app.demo_workflow._load_board_payload", return_value=mocks["board"]):
                        with patch("src.app.demo_workflow._run_risk_plan_report", return_value=mocks["risk-report"]):
                            with patch("src.app.demo_workflow._run_ai_research_batch", return_value=mocks["ai-batch"]):
                                with patch("src.app.demo_workflow._run_supervisor_daily", return_value=mocks["supervisor"]):
                                    with patch("src.app.demo_workflow._run_ship_mode", return_value=mocks["ship"]):
                                        with patch("src.app.demo_workflow._run_dashboard_audit", return_value=mocks["dashboard"]):
                                            with patch("src.app.demo_workflow._run_blocker_report", return_value=mocks["blockers"]):
                                                with patch("src.app.demo_workflow._build_ticker_summary_table", side_effect=fake_ticker_table):
                                                    with patch("src.app.demo_workflow._top5_summary", side_effect=fake_top5):
                                                        with patch("src.app.demo_workflow._check_supervisor_route", return_value={"route": "/research/supervisor", "status": "ok"}):
                                                            result = run_demo_workflow(["PLTR"], safe=True)
        assert result.get("safe_mode") is True
        assert result.get("report_paths")
        assert any(s.get("step") == "datafill-run" and s.get("status") == "skipped" for s in result.get("workflow_steps") or [])
        console = format_demo_workflow_console(result)
        assert "DEMO-WORKFLOW1" in console or "Demo Workflow" in console

    def test_default_tickers(self):
        assert "PLTR" in DEFAULT_DEMO_TICKERS
        assert len(DEFAULT_DEMO_TICKERS) == 5
