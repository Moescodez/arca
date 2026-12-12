"""Tests for analyst execution audit (EXEC1A)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.analyst.analyst_execution_audit import (
    audit_ticker_record,
    format_audit_console,
    run_analyst_execution_audit,
    write_analyst_execution_audit,
)
from src.opportunity.scoring import rank_opportunities


def _complete_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "A",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Watchlist Candidates",
        "company_evaluation_label": "Strong Foundation",
        "historical_dependability_label": "DEVELOPING",
        "options_label": "Options Suitable",
        "likely_move_driver": "Sector-driven",
        "catalyst_type": "earnings",
        "categories": ["Custom Watchlist"],
        "source_confidence_score": 82.5,
        "source_confidence_label": "High",
        "source_agreement_status": "Strong",
        "ohlcv_source": "yahoo",
        "price_source": "yahoo",
        "cache_used": "yes",
    }
    rec.update(overrides)
    return rank_opportunities([rec])[0]


class TestAnalystExecutionAudit:
    def test_detects_complete_analyst_reports(self):
        rec = _complete_record()
        audit = audit_ticker_record(rec)
        assert audit.execution_status in ("PASS", "WARNING")
        assert len(audit.desks_passed) >= 5
        assert audit.source_confidence_present
        assert audit.final_summary_present

    def test_detects_missing_desk(self):
        rec = _complete_record()
        rec["analyst_reports"] = {"research_board": {"final_research_summary": "x"}}
        audit = audit_ticker_record(rec)
        assert audit.desks_missing
        assert audit.execution_status == "FAIL"

    def test_detects_missing_source_confidence(self):
        rec = _complete_record(
            source_confidence_score=None,
            source_confidence_label="",
            source_agreement_status="",
        )
        reports = rec.get("analyst_reports") or {}
        for desk in ("fundamentals", "technical", "catalyst_quartr", "backtest", "options", "risk"):
            reports.setdefault(desk, {"summary": "x"})
        rec["analyst_reports"] = reports
        audit = audit_ticker_record(rec)
        assert not audit.source_confidence_present
        assert audit.execution_status == "FAIL"

    def test_detects_missing_final_summary(self):
        rec = _complete_record()
        reports = rec.get("analyst_reports") or {}
        board = reports.get("research_board") or {}
        board.pop("final_research_summary", None)
        board.pop("research_classification", None)
        reports["research_board"] = board
        rec["analyst_reports"] = reports
        audit = audit_ticker_record(rec)
        assert not audit.final_summary_present

    def test_handles_empty_watchlist(self, tmp_path):
        empty_json = tmp_path / "empty.json"
        empty_json.write_text(json.dumps({"records": []}), encoding="utf-8")
        result = run_analyst_execution_audit(json_path=empty_json)
        assert result.total_tickers == 0
        assert result.analyst_pipeline_status == "FAIL"

    def test_no_secrets_printed(self, tmp_path):
        rec = _complete_record()
        full = tmp_path / "board.json"
        full.write_text(json.dumps({"records": [rec]}), encoding="utf-8")
        result = run_analyst_execution_audit(json_path=full)
        console = format_audit_console(result)
        assert "ntn_" not in console
        assert "sk-" not in console

    def test_write_audit_reports(self, tmp_path):
        rec = _complete_record()
        full = tmp_path / "board.json"
        full.write_text(json.dumps({"records": [rec]}), encoding="utf-8")
        md, js, result = write_analyst_execution_audit(json_path=full, output_dir=tmp_path)
        assert Path(md).exists()
        assert Path(js).exists()
        assert result.total_tickers == 1
