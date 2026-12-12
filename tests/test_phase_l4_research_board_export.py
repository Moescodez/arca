"""Phase L4 — Research Board Excel sheet + CSV export."""

from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

import openpyxl
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.research_board_export import (
    RESEARCH_BOARD_EXPORT_COLUMNS,
    export_research_board_csv,
    research_board_row,
    research_board_rows_from_records,
)
from src.opportunity.scoring import rank_opportunities
from src.output.excel_reporter import SOXLExcelReporter


def _ranked_record(**overrides):
    rec = {
        "ticker": "PLTR",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "opportunity_tier": "Watchlist Candidates",
        "company_evaluation_label": "Strong Foundation",
        "historical_dependability_label": "DEVELOPING",
        "options_label": "Needs Chain Check",
        "likely_move_driver": "Sector-driven",
        "catalyst_type": "sector momentum",
        "categories": ["Watchlist Candidates", "Custom Watchlist"],
    }
    rec.update(overrides)
    return rank_opportunities([rec])[0]


class TestPhaseL4ResearchBoardExport:
    def test_excel_research_board_summary_sheet_exists(self, tmp_path):
        ranked = _ranked_record()
        payload = build_grouped_opportunities([ranked])
        reporter = SOXLExcelReporter()
        reporter.output_dir = str(tmp_path)
        path = reporter.generate_category_workbook(
            [ranked],
            payload,
            universe_key="test",
            universe_label="Test",
        )
        wb = openpyxl.load_workbook(path, read_only=True)
        assert "Research Board Summary" in wb.sheetnames
        ws = wb["Research Board Summary"]
        headers = [c.value for c in ws[1]]
        assert headers == list(RESEARCH_BOARD_EXPORT_COLUMNS)
        assert ws.max_row >= 2
        wb.close()

    def test_csv_export_created_with_columns(self, tmp_path):
        ranked = _ranked_record()
        path = export_research_board_csv([ranked], output_dir=str(tmp_path))
        assert Path(path).exists()
        with open(path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == list(RESEARCH_BOARD_EXPORT_COLUMNS)
            rows = list(reader)
        assert len(rows) >= 2
        assert rows[0]["ticker"] == "PLTR"
        assert rows[0]["research_classification"]

    def test_missing_analyst_fields_do_not_crash_export(self):
        bare = {"ticker": "XYZ", "category": "Custom Watchlist", "categories": ["Custom Watchlist"]}
        row = research_board_row(bare, "Custom Watchlist")
        assert row["ticker"] == "XYZ"
        assert row["research_classification"] == "" or row["research_classification"]
        rows = research_board_rows_from_records([bare])
        assert len(rows) == 1

    def test_compact_console_unaffected(self):
        ranked = _ranked_record()
        payload = build_grouped_opportunities([ranked])
        compact = format_grouped_console(payload, ranked=[ranked], verbose=False)
        assert "RANKED RESEARCH BOARD SUMMARY" in compact
        assert "PLTR Research Board:" not in compact

    def test_export_from_latest_watchlist(self, tmp_path, monkeypatch):
        from src.opportunity import research_board_export as mod

        ranked = _ranked_record()
        out_dir = tmp_path / "outputs"
        out_dir.mkdir()
        watchlist = out_dir / "opportunity_watchlist_test.json"
        watchlist.write_text(
            '{"watchlist": [{"ticker": "PLTR", "setup_label": "B", "trade_bias": "long", '
            '"data_status": "OK", "risk_status": "OK", "trade_allowed": true, '
            '"opportunity_tier": "Watchlist Candidates", "categories": ["Custom Watchlist"]}]}',
            encoding="utf-8",
        )
        monkeypatch.setattr(mod, "find_latest_watchlist_path", lambda **_kw: watchlist)
        csv_path, src, json_path = mod.export_research_board_from_latest_watchlist(
            output_dir=str(tmp_path / "reports")
        )
        assert json_path.endswith(".json")
        assert src == str(watchlist)
        assert Path(csv_path).exists()

    def test_export_prefers_newer_watchlist_over_stale_board(self, tmp_path, monkeypatch):
        from src.opportunity import research_board_export as mod

        out_dir = tmp_path / "outputs"
        reports = tmp_path / "reports"
        out_dir.mkdir()
        reports.mkdir()

        old_watchlist = out_dir / "opportunity_watchlist_20260614_230000.json"
        old_watchlist.write_text(
            '{"watchlist": [{"ticker": "NVDA", "setup_label": "No Trade", "trade_bias": "watch", '
            '"data_status": "OK", "categories": ["Custom Watchlist"]}]}',
            encoding="utf-8",
        )
        new_watchlist = out_dir / "opportunity_watchlist_20260614_232013.json"
        new_watchlist.write_text(
            '{"watchlist": [{"ticker": "NVDA", "setup_label": "A", "trade_bias": "short", '
            '"data_status": "OK", "categories": ["Custom Watchlist"]}]}',
            encoding="utf-8",
        )
        board = reports / "research_board_full_stale.json"
        board.write_text(
            json.dumps(
                {
                    "source_watchlist": str(old_watchlist),
                    "records": [{"ticker": "NVDA", "setup_label": "No Trade", "trade_bias": "watch"}],
                }
            ),
            encoding="utf-8",
        )
        # Touch board after new watchlist so naive mtime logic would pick the stale board.
        import os
        import time

        time.sleep(0.02)
        os.utime(board, (time.time() + 10, time.time() + 10))

        monkeypatch.setattr(mod, "find_latest_watchlist_path", lambda **_kw: new_watchlist)
        monkeypatch.setattr(mod, "find_latest_research_board_json", lambda *_a, **_kw: board)

        _, src, json_path = mod.export_research_board_from_latest_watchlist(output_dir=str(reports))
        assert src == str(new_watchlist)
        payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
        assert payload["records"][0]["setup_label"] == "A"
