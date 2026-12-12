"""Tests for Notion sync field derivation and pipeline audit."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from src.integrations.notion_pipeline_audit import (
    format_pipeline_audit_console,
    run_notion_pipeline_audit,
)
from src.integrations.notion_sync_fields import (
    derive_notion_sync_status,
    normalize_manual_review_priority,
    resolve_source_confidence_score,
)
from src.opportunity.research_board_export import (
    RESEARCH_BOARD_EXPORT_COLUMNS,
    export_research_board_csv,
    research_board_row,
)
from src.opportunity.scoring import rank_opportunities


def _ranked(**overrides):
    rec = {
        "ticker": "AAPL",
        "setup_label": "A",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Trade-Ready Opportunities",
        "company_evaluation_label": "Strong Foundation",
        "historical_dependability_label": "DEVELOPING",
        "options_label": "Options Suitable",
        "likely_move_driver": "Sector-driven",
        "catalyst_type": "earnings",
        "categories": ["Custom Watchlist"],
        "source_confidence_score": 82.5,
        "source_confidence_label": "High",
        "source_agreement_status": "Strong",
    }
    rec.update(overrides)
    return rank_opportunities([rec])[0]


class TestNotionSyncFields:
    def test_normalize_manual_review_priority(self):
        assert normalize_manual_review_priority("high") == "High"
        assert normalize_manual_review_priority("medium-high") == "Medium-High"

    def test_derive_status_review_for_trade_ready(self):
        rec = _ranked(opportunity_tier="Trade-Ready Opportunities")
        assert derive_notion_sync_status(rec) == "Review"

    def test_derive_status_reference_for_avoid(self):
        rec = {
            "research_classification": "Avoid / Poor Evidence",
            "manual_review_priority": "low",
        }
        assert derive_notion_sync_status(rec) == "Reference"

    def test_resolve_source_confidence_score_from_record(self):
        rec = _ranked(source_confidence_score=77.0)
        assert resolve_source_confidence_score(rec) == 77.0

    def test_resolve_source_confidence_score_from_label(self):
        rec = {"source_confidence_label": "Medium"}
        assert resolve_source_confidence_score(rec) == 60.0


class TestResearchBoardExportNotionFields:
    def test_export_includes_status_and_score(self, tmp_path):
        rec = {
            "ticker": "TEST",
            "opportunity_tier": "Trade-Ready Opportunities",
            "manual_review_priority": "high",
            "research_classification": "High-Quality Candidate",
            "source_confidence_score": 82.5,
            "source_confidence_label": "High",
            "categories": ["Custom Watchlist"],
            "analyst_reports": {
                "research_board": {"research_classification": "High-Quality Candidate"},
            },
        }
        path = export_research_board_csv([rec], output_dir=str(tmp_path))
        with open(path, encoding="utf-8") as f:
            row = next(csv.DictReader(f))
        assert row["status"] == "Review"
        assert row["manual_review_priority"] == "High"
        assert row["source_confidence_score"] == "82.5"

    def test_export_columns_include_notion_sync_fields(self):
        assert "status" in RESEARCH_BOARD_EXPORT_COLUMNS
        assert "source_confidence_score" in RESEARCH_BOARD_EXPORT_COLUMNS


def _full_audit_row(**overrides) -> dict:
    """Synthetic export row with all core + Notion sync fields populated."""
    row = {col: "x" for col in RESEARCH_BOARD_EXPORT_COLUMNS}
    row.update(
        {
            "ticker": "AAPL",
            "universe": "opportunity_scan",
            "category": "Mega-Cap Tech",
            "sector": "Technology",
            "theme": "Mega-Cap Tech",
            "status": "Review",
            "manual_review_priority": "High",
            "research_classification": "High-Quality Candidate",
            "analyst_consensus": "Supportive",
            "fundamentals_label": "Strong Foundation",
            "fundamentals_score": "80.0",
            "technical_grade": "A",
            "technical_score": "84.0",
            "technical_bias": "long",
            "catalyst_label": "Mixed / Momentum Move",
            "catalyst_score": "60.0",
            "move_driver": "Mixed",
            "backtest_edge_label": "DEVELOPING",
            "options_label": "Options Suitable",
            "risk_label": "OK",
            "source_confidence_score": "85.0",
            "source_confidence_label": "High",
            "source_agreement_status": "Strong",
            "generated_at": "2026-06-07T12:00:00+00:00",
        }
    )
    row.update(overrides)
    return row


class TestNotionPipelineAudit:
    def _write_csv(self, path: Path, rows: list) -> None:
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(RESEARCH_BOARD_EXPORT_COLUMNS))
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in RESEARCH_BOARD_EXPORT_COLUMNS})

    def test_audit_passes_well_filled_export(self, tmp_path):
        self._write_csv(tmp_path / "board.csv", [_full_audit_row()])
        result = run_notion_pipeline_audit(tmp_path / "board.csv")
        assert "status" not in result.zero_fill_notion_properties
        assert result.passed

    def test_dashboard_sync_fields_present_in_schema(self):
        from src.integrations.notion_sync_schema import (
            DASHBOARD_ROW_SYNC_PROPERTIES,
            NOTION_SYNC_DATABASE_SCHEMA,
            REQUIRED_SYNC_PROPERTIES,
        )

        assert "research_page_handle" in NOTION_SYNC_DATABASE_SCHEMA
        assert "latest_audit_status" in REQUIRED_SYNC_PROPERTIES
        assert "research_classification" in DASHBOARD_ROW_SYNC_PROPERTIES

    def test_audit_fails_missing_status_column(self, tmp_path):
        row = _full_audit_row()
        cols = [c for c in RESEARCH_BOARD_EXPORT_COLUMNS if c not in ("status", "source_confidence_score")]
        with open(tmp_path / "old.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=cols)
            writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in cols})
        result = run_notion_pipeline_audit(tmp_path / "old.csv")
        assert not result.passed
        assert any("status" in f for f in result.failures)

    def test_format_console_includes_pass_fail(self, tmp_path):
        self._write_csv(tmp_path / "board.csv", [_full_audit_row()])
        result = run_notion_pipeline_audit(tmp_path / "board.csv")
        text = format_pipeline_audit_console(result)
        assert "NOTION PIPELINE AUDIT" in text
        assert "PASS" in text or "FAIL" in text
