"""V2 master build — phases A–J integration tests."""

from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.doctor import format_doctor_console, run_doctor
from src.app.research_session import build_research_session_payload, format_research_session_markdown
from src.app.v2_validation_report import build_v2_report_payload, write_v2_upgrade_report
from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    dedupe_rows_by_ticker,
    sync_research_board_csv,
    validate_notion_database,
)
from src.learning.outcome_tracker import build_outcome_summary, log_outcome
from src.opportunity.backtest_validation import enrich_backtest_validation
from src.opportunity.confidence_scoring import enrich_confidence_scoring
from src.opportunity.options_chain_checklist import enrich_options_chain_checklist
from src.opportunity.scoring import rank_opportunities
from src.opportunity.watch_reason_tracker import enrich_watch_reason_tracker


def _base_record(**overrides):
    rec = {
        "ticker": "PLTR",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "BAD_RISK",
        "trade_allowed": False,
        "opportunity_tier": "Watchlist Candidates",
        "company_evaluation_score": 75,
        "technical_composite_score": 62,
        "catalyst_composite_score": 55,
        "options_label": "Needs Chain Check",
        "historical_dependability_label": "INSUFFICIENT",
        "historical_sample_size": 3,
        "data_integrations": {"sentiment": "skipped", "quartr_research": "missing"},
        "analyst_reports": {
            "fundamentals": {"fundamentals_score": 75, "confidence": "medium"},
            "technical": {"technical_score": 62, "confidence": "medium"},
            "catalyst_quartr": {
                "catalyst_score": 55,
                "confidence": "low",
                "missing_catalyst_inputs": ["News"],
            },
            "options": {"options_label": "Needs Chain Check"},
            "risk": {"risk_label": "BAD_RISK"},
            "research_board": {
                "research_classification": "Watchlist Candidate",
                "questions_to_answer_before_deciding": "Is catalyst durable?",
            },
        },
    }
    rec.update(overrides)
    return rec


class TestPhaseADoctor:
    def test_doctor_runs(self):
        report = run_doctor()
        assert report.get("python_executable")
        assert "packages_missing" in report

    def test_doctor_no_secrets_in_output(self):
        report = run_doctor()
        out = format_doctor_console(report)
        assert "sk-" not in out.lower()
        for status in (report.get("api_keys") or {}).values():
            assert "chars" in status or status == "NOT_SET"

    def test_doctor_cli_wired(self):
        import main

        assert hasattr(main, "run_doctor")


class TestPhaseBPerformance:
    def test_fast_flag_wired(self):
        import main

        src = inspect.getsource(main.run_scan_universe)
        assert "fast_mode=_parse_fast_flag()" in src

    def test_timing_summary_module(self):
        from src.app.scan_timing import ScanSectionTimer

        t = ScanSectionTimer(enabled=True)
        t.start("market data fetch")
        t.finish("market data fetch")
        t.print_summary(total_elapsed=1.5)
        assert "market data fetch" in t.elapsed


class TestPhaseCNotion:
    def test_dedupe_ticker(self):
        rows = [
            {"ticker": "PLTR", "fundamentals_score": "70", "category": "A"},
            {"ticker": "PLTR", "fundamentals_score": "85", "category": "B"},
            {"ticker": "AMD", "fundamentals_score": "60", "category": "C"},
        ]
        out = dedupe_rows_by_ticker(rows)
        assert len(out) == 2
        pltr = next(r for r in out if r["ticker"] == "PLTR")
        assert pltr["fundamentals_score"] == "85"

    def test_page_id_error(self):
        client = MagicMock()
        client.data_sources.retrieve.side_effect = Exception("not found")
        client.databases.retrieve.side_effect = Exception("not found")
        client.pages.retrieve.return_value = {"object": "page", "id": "5b6f1271437f4a6fa498110c2bb36cb7"}
        with pytest.raises(NotionSyncConfigError, match="page, not a database"):
            validate_notion_database(client, "5b6f1271437f4a6fa498110c2bb36cb7")

    def test_dry_run_no_create(self, tmp_path):
        csv_path = tmp_path / "board.csv"
        csv_path.write_text("ticker,generated_at\nPLTR,2026-06-04\n", encoding="utf-8")
        result = sync_research_board_csv(
            csv_path,
            dry_run=True,
            dedupe_ticker=True,
            api_key="test-key",
            database_id="a" * 32,
        )
        assert result.dry_run is True
        assert result.created == 1


class TestPhaseDResearchSession:
    def test_handles_missing_watchlist(self):
        payload = build_research_session_payload(watchlist_path=Path("/nonexistent.json"))
        assert payload.get("error")

    def test_no_trade_wording(self):
        payload = {
            "generated_at": "2026-06-04",
            "source_watchlist": "x.json",
            "records_count": 1,
            "market_context": {},
            "top_research_candidates": [],
            "strong_watchlist_candidates": [],
            "risk_problems": [],
            "avoid_poor_evidence": [],
            "manual_checks_needed": [],
            "quartr_notes_needed": [],
            "options_chain_checks": [],
        }
        md = format_research_session_markdown(payload)
        assert "buy" not in md.lower()
        assert "sell" not in md.lower()


class TestPhaseEWatchReason:
    def test_risk_problem_creates_fix_requirements(self):
        updates = enrich_watch_reason_tracker(_base_record())
        assert updates["what_would_improve_setup"]

    def test_missing_quartr_manual_check(self):
        updates = enrich_watch_reason_tracker(_base_record())
        assert "Quartr" in updates["next_manual_check"] or "Quartr" in updates["what_would_improve_setup"]


class TestPhaseFConfidence:
    def test_missing_data_lowers_confidence(self):
        updates = enrich_confidence_scoring(_base_record())
        assert updates["catalyst_confidence_label"] in (
            "Low Confidence",
            "Medium Confidence",
            "Insufficient Data",
        )

    def test_classification_unchanged_after_confidence(self):
        rec = _base_record()
        tier_before = rec["opportunity_tier"]
        ranked = rank_opportunities([rec])
        assert ranked[0]["opportunity_tier"] == tier_before


class TestPhaseGOptionsChecklist:
    def test_risk_gate_blocks_clean_wording(self):
        updates = enrich_options_chain_checklist(_base_record())
        assert updates["option_chain_check_required"] is False
        assert "not recommended" in updates["suggested_contract_research_notes"].lower()

    def test_clean_setup_manual_review(self):
        rec = _base_record(risk_status="OK", trade_allowed=True, setup_label="A")
        updates = enrich_options_chain_checklist(rec)
        assert "manual" in updates["suggested_contract_research_notes"].lower()


class TestPhaseHBacktestValidation:
    def test_insufficient_sample_marked(self):
        updates = enrich_backtest_validation(_base_record())
        assert updates["backtest_insufficient_sample"] is True

    def test_missing_report_safe(self):
        updates = enrich_backtest_validation(_base_record())
        assert "backtest_stale_warning" in updates


class TestPhaseIOutcomes:
    def test_outcome_log_created(self, tmp_path, monkeypatch):
        from src.learning import outcome_tracker as ot

        monkeypatch.setattr(ot, "OUTCOMES_DIR", tmp_path / "outcomes")
        path = log_outcome(ticker="PLTR", what_happened="Thesis held", lesson="Volume confirmed")
        assert Path(path).exists()

    def test_summary_empty_safe(self, tmp_path, monkeypatch):
        from src.learning import outcome_tracker as ot

        monkeypatch.setattr(ot, "OUTCOMES_DIR", tmp_path / "outcomes")
        (tmp_path / "outcomes").mkdir(parents=True)
        summary = build_outcome_summary()
        assert summary["total_tracked"] == 0


class TestPhaseJV2Report:
    def test_v2_report_writes(self, tmp_path, monkeypatch):
        from src.app import v2_validation_report as v2

        monkeypatch.setattr(v2, "ROOT", tmp_path)
        paths = write_v2_upgrade_report(run_tests=False)
        assert Path(paths["markdown_path"]).exists()
        assert Path(paths["json_path"]).exists()

    def test_v2_payload_has_phases(self):
        payload = build_v2_report_payload(run_tests=False)
        assert len(payload.get("v2_phases_completed") or []) >= 10
