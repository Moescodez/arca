"""Phase P2 — PLTR driver ecosystem summary."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.opportunity_universes import PLTR_DRIVER_GROUPS
from src.opportunity.pltr_driver_summary import (
    build_pltr_driver_summary,
    format_pltr_driver_console,
    pltr_driver_summary_excel_rows,
)


def _driver_rec(ticker: str, composite: float):
    return {
        "ticker": ticker,
        "catalyst_composite_score": composite,
        "analyst_reports": {
            "catalyst_quartr": {"catalyst_score": composite, "catalyst_grade": "B"},
        },
    }


class TestP2PltrDriverSummary:
    def test_driver_groups_exist(self):
        assert len(PLTR_DRIVER_GROUPS) == 4

    def test_missing_group_data_safe(self):
        summary = build_pltr_driver_summary([])
        assert summary["overall_pltr_driver_strength"] == "Missing Data"
        assert "Missing Data" in summary["cloud_infrastructure_strength"]

    def test_overall_label_from_groups(self):
        records = [
            _driver_rec("ORCL", 75),
            _driver_rec("MSFT", 72),
            _driver_rec("AMZN", 78),
            _driver_rec("ACN", 60),
            _driver_rec("BAH", 58),
            _driver_rec("LDOS", 62),
            _driver_rec("SAIC", 55),
            _driver_rec("LMT", 70),
            _driver_rec("HCA", 65),
        ]
        summary = build_pltr_driver_summary(records)
        assert summary["overall_pltr_driver_strength"] in ("Strong", "Mixed", "Weak")
        assert summary["strongest_driver_group"] != "N/A"

    def test_console_research_wording(self):
        summary = build_pltr_driver_summary([_driver_rec("ORCL", 80)])
        text = format_pltr_driver_console(summary)
        assert "PLTR ecosystem context appears" in text
        assert "not a buy/sell" in text.lower()

    def test_json_fields(self):
        summary = build_pltr_driver_summary([_driver_rec("HCA", 66)])
        assert "driver_strength_summary" in summary
        assert "healthcare_expansion_strength" in summary

    def test_excel_rows(self):
        summary = build_pltr_driver_summary([_driver_rec("ORCL", 70)])
        rows = pltr_driver_summary_excel_rows(summary)
        assert rows[0][0] == "section"
        assert any(r[0] == "overall" for r in rows)

    def test_excel_sheet_on_pltr_workbook(self):
        from src.opportunity.grouping import build_grouped_opportunities
        from src.output.excel_reporter import SOXLExcelReporter

        records = [_driver_rec(t, 70) for t in ("ORCL", "MSFT", "AMZN")]
        summary = build_pltr_driver_summary(records)
        payload = build_grouped_opportunities(records)
        path = SOXLExcelReporter().generate_category_workbook(
            records,
            payload,
            universe_key="pltr_drivers",
            universe_label="PLTR Driver Universe",
            pltr_driver_summary=summary,
        )
        import openpyxl

        wb = openpyxl.load_workbook(path)
        assert "PLTR Driver Summary" in wb.sheetnames
