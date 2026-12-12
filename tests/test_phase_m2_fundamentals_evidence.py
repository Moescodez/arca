"""Phase M2 — Fundamentals evidence pack."""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import patch

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.analyst_reports import build_analyst_reports, enrich_analyst_reports
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.research_board_export import fundamentals_evidence_rows_from_records
from src.opportunity.scoring import rank_opportunities
from src.output.excel_reporter import SOXLExcelReporter
from src.strategy.company_evaluation import clear_company_evaluation_cache, enrich_company_evaluation
from src.strategy.fundamentals_evidence import (
    build_fundamentals_evidence_table,
    build_special_evidence_table,
    format_fundamentals_compact_console,
)
from src.strategy.fundamentals_analyst import apply_fundamentals_blueprint

STRONG_FUND = {
    "available": True,
    "ticker": "NVDA",
    "market_cap": 2500e9,
    "profit_margin": 0.55,
    "operating_margin": 0.45,
    "revenue_growth": 0.35,
    "earnings_growth": 0.40,
    "total_cash": 20e9,
    "total_debt": 10e9,
    "free_cashflow": 25e9,
    "sector": "Technology",
    "trailing_pe": 45.0,
    "beta": 1.6,
    "average_volume": 40_000_000,
}


def _base_record(**overrides):
    rec = {
        "ticker": "NVDA",
        "sector": "Technology",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "catalyst_score": 60.0,
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_company_evaluation_cache()
    yield
    clear_company_evaluation_cache()


class TestPhaseM2FundamentalsEvidence:
    def test_evidence_has_all_13_categories(self):
        table = build_fundamentals_evidence_table(_base_record(), STRONG_FUND)
        assert len(table) == 13
        names = {r["category"] for r in table}
        assert "Business Quality" in names
        assert "Risk Flags" in names

    def test_missing_data_marked_for_quartr_categories(self):
        table = build_fundamentals_evidence_table(_base_record(), STRONG_FUND)
        mgmt = next(r for r in table if r["category_key"] == "management_execution")
        assert mgmt["missing_data"] is True
        assert "Catalyst Research" in mgmt["evidence"]

    def test_top_strengths_and_risks_populated(self):
        out = apply_fundamentals_blueprint(_base_record(), STRONG_FUND)
        desk = build_analyst_reports({**_base_record(), **out})["fundamentals"]
        assert len(desk["top_fundamental_strengths"]) >= 1
        assert desk["confidence_explanation"]
        assert len(desk["fundamentals_evidence"]) == 13

    def test_etf_evidence_not_company_style(self):
        table = build_special_evidence_table(mode="etf")
        assert len(table) == 13
        assert all(r["missing_data"] for r in table)
        assert "ETF" in table[0]["evidence"]
        out = apply_fundamentals_blueprint(
            _base_record(ticker="SOXL", scan_group="primary_leveraged_etfs"),
            {"available": True, "is_etf": True},
        )
        desk = build_analyst_reports({**_base_record(ticker="SOXL"), **out})["fundamentals"]
        assert desk["company_label"] == "ETF / Foundation N/A"
        assert desk["fundamentals_score"] is None

    def test_compact_console_stays_concise(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND},
        ):
            ranked = rank_opportunities([rec])[0]
        payload = build_grouped_opportunities([ranked])
        text = format_grouped_console(payload, ranked=[ranked], verbose=False)
        assert "Fundamentals:" in text
        assert "PLTR Research Board:" not in text
        fund_lines = [ln for ln in text.splitlines() if "Fundamentals:" in ln]
        assert fund_lines
        assert len(fund_lines[0]) < 200

    def test_json_contains_full_evidence(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND},
        ):
            ranked = rank_opportunities([rec])[0]
        fund = ranked["analyst_reports"]["fundamentals"]
        assert "fundamentals_evidence" in fund
        assert len(fund["fundamentals_evidence"]) == 13
        blob = json.dumps(fund["fundamentals_evidence"])
        assert "Business Quality" in blob

    def test_excel_fundamentals_evidence_sheet(self, tmp_path):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND},
        ):
            ranked = rank_opportunities([rec])[0]
        payload = build_grouped_opportunities([ranked])
        reporter = SOXLExcelReporter()
        reporter.output_dir = str(tmp_path)
        path = reporter.generate_category_workbook([ranked], payload, universe_key="m2", universe_label="M2")
        wb = openpyxl.load_workbook(path, read_only=True)
        assert "Fundamentals Evidence" in wb.sheetnames
        ws = wb["Fundamentals Evidence"]
        assert ws.max_row >= 14
        flat = fundamentals_evidence_rows_from_records([ranked])
        assert len(flat) == 13
        wb.close()

    def test_format_fundamentals_compact_line(self):
        rec = _base_record()
        with patch(
            "src.strategy.company_evaluation.fetch_yahoo_fundamentals",
            return_value={**STRONG_FUND},
        ):
            ranked = rank_opportunities([rec])[0]
        line = format_fundamentals_compact_console(ranked)
        assert line.startswith("Fundamentals:")
        assert "Strengths:" in line
        assert "Missing:" in line
