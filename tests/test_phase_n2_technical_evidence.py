"""Phase N2 — Technical evidence pack."""

from __future__ import annotations

import json
import os
import sys

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.analyst_reports import build_analyst_reports
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.research_board_export import technical_evidence_rows_from_records
from src.opportunity.scoring import rank_opportunities
from src.output.excel_reporter import SOXLExcelReporter
from src.strategy.technical_analyst import apply_technical_blueprint, evaluate_technical_categories
from src.strategy.technical_evidence import format_technical_compact_console
from tests.test_phase_n1_technical_blueprint import _strong_record


class TestPhaseN2TechnicalEvidence:
    def test_technical_evidence_has_13_categories(self):
        rec = _strong_record()
        _, _, rows = evaluate_technical_categories(rec)
        assert len(rows) == 13
        assert rows[0]["category"]
        assert "weight" in rows[0]
        assert "evidence" in rows[0]

    def test_missing_ohlcv_does_not_crash(self):
        rec = _strong_record(data_status="BAD_DATA", data_sources={"market_data": "missing"})
        desk = build_analyst_reports({**rec, **apply_technical_blueprint(rec)})["technical"]
        assert len(desk["technical_evidence"]) == 13
        assert all(r["missing_data"] for r in desk["technical_evidence"])

    def test_weak_volume_risk(self):
        rec = _strong_record(volume_confirmation="Not confirmed")
        updates = apply_technical_blueprint(rec)
        risks = updates["_top_technical_risks"] + updates["_technical_risks"]
        assert any("volume" in r.lower() for r in risks)

    def test_bad_rr_risk(self):
        rec = _strong_record(risk_plan={"rr_quality": "BAD", "invalidation_quality": "OK"})
        updates = apply_technical_blueprint(rec)
        risks = updates["_top_technical_risks"] + updates["_technical_risks"]
        assert any("r/r" in r.lower() for r in risks)

    def test_backtest_avoid_risk(self):
        rec = _strong_record(historical_dependability_label="AVOID", backtest_context_available=True)
        updates = apply_technical_blueprint(rec)
        risks = " ".join(updates["_top_technical_risks"] + updates["_technical_risks"]).lower()
        assert "avoid" in risks or "backtest" in risks

    def test_required_n2_fields(self):
        rec = _strong_record()
        desk = build_analyst_reports({**rec, **apply_technical_blueprint(rec)})["technical"]
        for key in (
            "technical_evidence",
            "top_technical_strengths",
            "top_technical_risks",
            "missing_technical_inputs",
            "technical_confidence_explanation",
        ):
            assert key in desk
        assert len(desk["technical_evidence"]) == 13

    def test_json_full_evidence(self):
        ranked = rank_opportunities([_strong_record()])[0]
        tech = ranked["analyst_reports"]["technical"]
        assert len(tech["technical_evidence"]) == 13
        assert "technical_confidence_explanation" in tech
        blob = json.dumps(tech["technical_evidence"])
        assert "Trend Structure" in blob

    def test_compact_console_concise(self):
        ranked = rank_opportunities([_strong_record()])[0]
        text = format_grouped_console(
            build_grouped_opportunities([ranked]),
            ranked=[ranked],
            verbose=False,
        )
        assert "Technical:" in text
        assert "Bias" in text
        assert "Strengths:" in text
        assert "Risks:" in text
        tech_lines = [ln for ln in text.splitlines() if ln.strip().startswith("Technical:")]
        assert tech_lines
        assert len(tech_lines[0]) < 220

    def test_excel_technical_evidence_sheet(self, tmp_path):
        ranked = rank_opportunities([_strong_record()])[0]
        payload = build_grouped_opportunities([ranked])
        reporter = SOXLExcelReporter()
        reporter.output_dir = str(tmp_path)
        path = reporter.generate_category_workbook(
            [ranked], payload, universe_key="n2", universe_label="N2"
        )
        wb = openpyxl.load_workbook(path, read_only=True)
        assert "Technical Evidence" in wb.sheetnames
        assert len(technical_evidence_rows_from_records([ranked])) == 13
        wb.close()


class TestExampleTechnicalEvidence:
    def test_amd_nvda_pltr_evidence_rows(self):
        cases = {
            "AMD": _strong_record(ticker="AMD", setup_label="B"),
            "NVDA": _strong_record(ticker="NVDA", setup_label="A"),
            "PLTR": _strong_record(
                ticker="PLTR",
                setup_label="B",
                volume_confirmation="Not confirmed",
            ),
        }
        for sym, rec in cases.items():
            desk = build_analyst_reports({**rec, **apply_technical_blueprint(rec)})["technical"]
            assert len(desk["technical_evidence"]) == 13
            vol_row = next(
                r for r in desk["technical_evidence"] if r["category_key"] == "volume_confirmation"
            )
            if sym == "PLTR":
                assert vol_row["score"] is not None and vol_row["score"] < 50
