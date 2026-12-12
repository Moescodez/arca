"""Tests for FULL-CYCLE1 orchestrator and scan-time enrichment."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.app.full_cycle import format_full_cycle_console, run_full_cycle
from src.data.datafill import enrichment_bridge as bridge


class TestEnrichmentBridgeFullCycle:
    def test_full_cycle_enrichment_stamps_provenance(self, tmp_path, monkeypatch):
        fund_dir = tmp_path / "data" / "cache" / "fundamentals"
        fund_dir.mkdir(parents=True)
        (fund_dir / "AMD_fundamentals_normalized.json").write_text(
            '{"normalized": {"sector": "Technology"}, "fields_present": 1}',
            encoding="utf-8",
        )
        monkeypatch.setattr(bridge, "ROOT", tmp_path)

        with patch("src.data.tv_equivalent.run.ticker_hub_payload", return_value={"available": True, "groups": {}}):
            out = bridge.enrich_record_full_cycle({"ticker": "AMD"}, cycle_id="full_cycle_test")

        assert out["full_cycle_id"] == "full_cycle_test"
        assert out["full_cycle_enriched_at"]
        assert out["record_provenance"]["full_cycle_id"] == "full_cycle_test"

    def test_enrich_records_if_needed_skips_stamped_records(self):
        stamped = {"ticker": "AMD", "full_cycle_enriched_at": "2026-06-10T00:00:00+00:00", "price": 100}
        out = bridge.enrich_records_if_needed([stamped])
        assert out[0]["price"] == 100


class TestRunFullCycle:
    def test_full_cycle_mocked_pipeline(self):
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
        scan_payload = {
            "journal_records": [{"ticker": "AMD", "full_cycle_id": "x", "full_cycle_enriched_at": "t", "risk_plan": {}}],
            "watchlist_path": "/tmp/w.json",
            "research_board_json_path": "/tmp/board.json",
            "research_board_csv_path": "/tmp/board.csv",
        }
        with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}), patch(
            "src.data.source_health_check.run_source_health_check", return_value={"overall_status": "PASS"}
        ), patch("src.data.source_health_check.write_source_health_check", return_value={"json": "/tmp/sh.json"}), patch(
            "src.app.opportunity_scan.scan_opportunity_universe",
            return_value=scan_payload,
        ) as mock_scan, patch(
            "src.research.build_risk_plans.build_risk_plans", return_value={"status": "ok", "tickers_processed": 1, "results": []}
        ), patch(
            "src.data.data_edge_verification.run_verify_data_edge",
            return_value={"DATA_EDGE_VERIFIED": "YES", "report_paths": {"json": "/tmp/edge.json"}},
        ), patch(
            "src.verification.evidence_report.run_evidence_report", return_value={"reports": [{}], "report_paths": {"json": "/tmp/ev.json"}}
        ), patch(
            "src.analyst.analyst_execution_audit.write_analyst_execution_audit",
            return_value=("/tmp/a.md", "/tmp/a.json", MagicMock(analyst_pipeline_status="PASS")),
        ), patch(
            "src.opportunity.backtest_first_ranker.rank_top_candidates_from_latest",
            return_value={"candidates": [{"rank": 1, "ticker": "AMD", "rank_score": 80, "hard_blocks": []}], "blocked_candidates": []},
        ), patch(
            "src.pro_dashboard.top5_dashboard.write_top5_dashboard",
            return_value={"md_path": "/tmp/top5.md", "json_path": "/tmp/top5.json"},
        ), patch(
            "src.pro_dashboard.market_summary.write_market_summary",
            return_value={"md_path": "/tmp/ms.md"},
        ), patch(
            "src.app.dashboard_audit.run_dashboard_audit", return_value={"pipeline_status": "PASS", "report_paths": {"json": "/tmp/da.json"}}
        ), patch(
            "src.research.full_cycle_validator.run_full_cycle_validation",
            return_value={"pipeline_status": "PASS", "report_paths": {"json": "/tmp/val.json"}},
        ), patch(
            "src.app.blocker_report.run_blocker_report", return_value={"answer_summary": "ok", "report_paths": {"json": "/tmp/br.json"}}
        ), patch(
            "src.app.research_session.write_research_session_report",
            return_value=("/tmp/rs.md", "/tmp/rs.json", {}),
        ), patch("src.app.full_cycle._write_full_cycle_report", return_value={"json": "/tmp/fc.json", "markdown": "/tmp/fc.md"}):
            result = run_full_cycle(argv)

        assert result["pipeline_status"] == "PASS"
        assert result["record_fingerprint"]
        mock_scan.assert_called_once()
        call_kw = mock_scan.call_args.kwargs
        assert call_kw.get("full_cycle_id")
        assert call_kw.get("apply_cache_enrichment") is True

    def test_stops_when_scan_produces_no_records(self):
        argv = ["main.py", "full-cycle-run", "--tickers", "AMD", "--skip-datafill", "--skip-tv", "--skip-research"]
        with patch("src.app.system_health.run_system_check", return_value={"overall_status": "PASS"}), patch(
            "src.data.source_health_check.run_source_health_check", return_value={"overall_status": "PASS"}
        ), patch("src.data.source_health_check.write_source_health_check", return_value={"json": "/tmp/sh.json"}), patch(
            "src.app.opportunity_scan.scan_opportunity_universe",
            return_value={"journal_records": []},
        ), patch("src.app.full_cycle._write_full_cycle_report", return_value={"json": "/tmp/fc.json"}):
            result = run_full_cycle(argv)

        assert result["pipeline_status"] == "FAIL"
        step_names = [s["step"] for s in result["steps"]]
        assert "scan-universe" in step_names

    def test_no_trade_language_in_console(self):
        result = {
            "full_cycle_id": "full_cycle_test",
            "pipeline_status": "PASS",
            "tickers": ["AMD"],
            "record_fingerprint": "abc",
            "steps": [{"step": "scan-universe", "status": "ok"}],
            "artifacts": {},
            "top5_summary": [],
            "next_manual_steps": ["Review evidence gates."],
            "report_paths": {},
        }
        text = format_full_cycle_console(result)
        assert "buy now" not in text.lower()
        assert "FULL-CYCLE1" in text
