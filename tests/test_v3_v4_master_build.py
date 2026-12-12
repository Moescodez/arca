"""V3/V4 master build integration tests."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.app.change_detection import detect_changes, format_what_changed_console
from src.app.dashboard_data import build_dashboard_payload, write_dashboard_data
from src.app.deep_dive import build_deep_dive_payload, format_deep_dive_markdown
from src.app.final_roadmap_report import build_final_roadmap_payload, write_final_roadmap_report
from src.app.ml_readiness_audit import build_ml_readiness_audit
from src.app.pltr_context import build_pltr_context_payload, format_pltr_context_console
from src.app.universe_comparison import compare_universes, format_compare_console
from src.app.v3_validation_report import write_v3_intelligence_report
from src.integrations.notion_sync_status import filter_rows_only_active, format_notion_status_console
from src.learning.calibration_report import build_calibration_report
from src.learning.learning_review_v4 import build_learning_review
from src.learning.rule_suggestions import build_rule_suggestions


class TestV3ACompare:
    def test_handles_missing_universe(self):
        payload = compare_universes(["nonexistent_a", "nonexistent_b"])
        assert payload.get("universe_keys")
        assert format_compare_console(payload)

    def test_no_scoring_import(self):
        import inspect
        from src.app import universe_comparison

        src = inspect.getsource(universe_comparison.compare_universes)
        assert "rank_opportunities" not in src


class TestV3BDeepDive:
    def test_missing_ticker_suggests_scan(self):
        payload = build_deep_dive_payload("ZZZZ")
        assert payload.get("error")
        assert "scan-universe" in payload.get("suggested_command", "")

    def test_no_trade_wording(self):
        payload = {
            "ticker": "PLTR",
            "generated_at": "2026-06-04",
            "research_board_summary": {},
            "confidence": {},
            "options_chain_checklist": {},
        }
        md = format_deep_dive_markdown({**payload, "error": None})
        assert "buy" not in md.lower()
        assert "sell" not in md.lower()


class TestV3CPltrContext:
    def test_runs_without_crash(self):
        payload = build_pltr_context_payload()
        out = format_pltr_context_console(payload)
        assert "PLTR" in out
        assert "buy" not in out.lower()


class TestV3DWhatChanged:
    def test_no_previous_scan(self):
        with patch("src.app.change_detection.list_watchlist_paths", return_value=[Path("/tmp/w.json")]):
            with patch("src.app.change_detection.load_watchlist_json", return_value={"watchlist": []}):
                payload = detect_changes()
        assert payload.get("message") or payload.get("changes") is not None

    def test_format_concise(self):
        out = format_what_changed_console({"current": "a", "previous": "b", "total_changes": 0, "changes": []})
        assert "WHAT CHANGED" in out


class TestV3ENotion:
    def test_only_active_filter(self):
        rows = [
            {"research_classification": "Strong Watchlist Candidate", "ticker": "PLTR"},
            {"research_classification": "Avoid / Poor Evidence", "ticker": "COIN"},
        ]
        out = filter_rows_only_active(rows)
        assert len(out) == 1
        assert out[0]["ticker"] == "PLTR"

    def test_notion_status_no_secrets(self):
        out = format_notion_status_console(
            {"notion_api_key": "SET", "database_id_masked": "abcd…wxyz", "latest_research_board_csv": None}
        )
        assert "sk-" not in out


class TestV3FDashboard:
    def test_dashboard_json_schema(self, tmp_path, monkeypatch):
        from src.app import dashboard_data as dd

        monkeypatch.setattr(dd, "ROOT", tmp_path)
        (tmp_path / "reports").mkdir()
        (tmp_path / "outputs").mkdir()
        payload = build_dashboard_payload()
        assert payload.get("schema_version") == "1.0"
        assert "system_status" in payload

    def test_write_dashboard(self, tmp_path, monkeypatch):
        from src.app import dashboard_data as dd

        monkeypatch.setattr(dd, "ROOT", tmp_path)
        (tmp_path / "reports").mkdir()
        (tmp_path / "outputs").mkdir()
        path = write_dashboard_data()
        assert Path(path).exists()


class TestV3GReport:
    def test_v3_report_writes(self, tmp_path, monkeypatch):
        from src.app import v3_validation_report as v3

        monkeypatch.setattr(v3, "ROOT", tmp_path)
        paths = write_v3_intelligence_report()
        assert Path(paths["markdown_path"]).exists()


class TestV4Calibration:
    def test_no_outcomes_safe(self):
        report = build_calibration_report()
        assert report.get("total_outcomes") == 0 or report.get("total_outcomes") >= 0

    def test_rule_suggestions_no_auto_change(self):
        sug = build_rule_suggestions()
        assert "suggestions" in sug
        text = json.dumps(sug)
        assert "auto" not in text.lower() or "no automatic" in text.lower()


class TestV4MLReadiness:
    def test_no_training(self):
        audit = build_ml_readiness_audit()
        assert audit.get("ml_training_performed") is False


class TestV4LearningReview:
    def test_handles_empty(self):
        review = build_learning_review()
        assert "lessons_learned" in review
        assert "buy" not in json.dumps(review).lower()


class TestV4FinalRoadmap:
    def test_final_roadmap_writes(self, tmp_path, monkeypatch):
        from src.app import final_roadmap_report as fr

        monkeypatch.setattr(fr, "ROOT", tmp_path)
        paths = write_final_roadmap_report()
        assert Path(paths["markdown_path"]).exists()
        payload = build_final_roadmap_payload()
        assert len(payload.get("v2_complete") or []) >= 10
