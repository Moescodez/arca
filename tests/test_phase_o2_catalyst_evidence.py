"""Phase O2 — Catalyst / Quartr evidence pack."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.catalyst_quartr_blueprint import CATALYST_QUARTR_CATEGORY_KEYS
from src.opportunity.analyst_reports import build_analyst_reports
from src.opportunity.console_compact import format_ticker_ranked_compact
from src.opportunity.research_board_export import catalyst_evidence_rows_from_records
from src.opportunity.scoring import rank_opportunities
from src.strategy.catalyst_evidence import build_catalyst_evidence_table
from src.strategy.catalyst_quartr_analyst import apply_catalyst_quartr_blueprint, build_catalyst_quartr_analyst_report


def _rec(**overrides):
    base = {
        "ticker": "AMD",
        "catalyst_type": "sector momentum",
        "move_quality": "Sector-Driven Move",
        "catalyst_score": 60.0,
        "likely_move_driver": "Sector-driven",
        "earnings_reaction_label": "No Clear Reaction",
        "sector_aligned": True,
        "market_aligned": True,
        "volume_confirmation": "Confirmed",
        "catalyst_volume_spike_ratio": 1.5,
        "data_sources": {"news": "available"},
        "data_integrations": {
            "earnings": "yahoo",
            "quartr_research": "missing",
            "move_attribution": "available",
        },
    }
    base.update(overrides)
    return base


class TestO2EvidenceTable:
    def test_evidence_has_all_categories(self):
        table = build_catalyst_evidence_table(_rec())
        assert len(table) == len(CATALYST_QUARTR_CATEGORY_KEYS)

    def test_missing_quartr_marked(self):
        table = build_catalyst_evidence_table(_rec())
        quartr_rows = [r for r in table if "Quartr" in r["category"]]
        assert quartr_rows
        assert any(r["missing_data"] for r in quartr_rows)

    def test_sector_driven_evidence(self):
        table = build_catalyst_evidence_table(_rec(sector_aligned=True))
        sector = next(r for r in table if r["category_key"] == "sector_alignment")
        assert sector["score"] is not None
        assert "aligned" in sector["evidence"].lower()

    def test_volume_evidence(self):
        table = build_catalyst_evidence_table(
            _rec(likely_move_driver="Momentum/volume-driven", catalyst_type="unusual volume")
        )
        vol = next(r for r in table if r["category_key"] == "volume_confirmation")
        assert vol["score"] is not None

    def test_unknown_driver_low_confidence(self):
        desk = build_catalyst_quartr_analyst_report(
            {**_rec(likely_move_driver="Unknown", catalyst_type="unknown"), **apply_catalyst_quartr_blueprint(_rec(likely_move_driver="Unknown", catalyst_type="unknown"))}
        )
        assert desk["catalyst_confidence"] == "low"


class TestO2DeskAndExport:
    def test_analyst_reports_has_catalyst_evidence(self):
        rec = {**_rec(), **apply_catalyst_quartr_blueprint(_rec())}
        desk = build_analyst_reports(rec)["catalyst_quartr"]
        assert "catalyst_evidence" in desk
        assert len(desk["catalyst_evidence"]) == 13
        assert desk["catalyst_confidence_explanation"]

    def test_excel_catalyst_evidence_sheet(self):
        from src.output.excel_reporter import SOXLExcelReporter
        from src.opportunity.grouping import build_grouped_opportunities

        ranked = rank_opportunities([_rec(ticker="NVDA")])
        payload = build_grouped_opportunities(ranked)
        path = SOXLExcelReporter().generate_category_workbook(
            ranked, payload, universe_key="o2_test", universe_label="O2 Test"
        )
        import openpyxl

        wb = openpyxl.load_workbook(path)
        assert "Catalyst Evidence" in wb.sheetnames

    def test_compact_console_catalyst_line(self):
        ranked = rank_opportunities([_rec()])
        lines = format_ticker_ranked_compact(ranked[0])
        text = "\n".join(lines)
        assert "Catalyst:" in text
        assert "Driver:" in text
        assert len(text) < 900

    def test_json_includes_evidence_via_rank(self):
        ranked = rank_opportunities([_rec()])
        evidence = (ranked[0].get("analyst_reports") or {}).get("catalyst_quartr", {}).get(
            "catalyst_evidence"
        )
        assert evidence
        rows = catalyst_evidence_rows_from_records(ranked)
        assert len(rows) >= 13
