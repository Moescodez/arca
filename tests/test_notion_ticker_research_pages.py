"""Tests for per-ticker Notion research pages (EXEC1C)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from src.integrations.notion_ticker_research_pages import (
    build_ticker_dossier_markdown,
    sync_ticker_research_pages,
)
from src.opportunity.scoring import rank_opportunities


def _ranked(**overrides):
    rec = {
        "ticker": "NVDA",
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
        "source_confidence_score": 80.0,
        "source_agreement_status": "Strong",
        "ohlcv_source": "yahoo",
        "price_source": "yahoo",
    }
    rec.update(overrides)
    return rank_opportunities([rec])[0]


class TestNotionTickerResearchPages:
    def test_page_content_from_fixture(self):
        md = build_ticker_dossier_markdown(_ranked(), audit_status="PASS")
        assert "NVDA — Research Dossier" in md
        assert "Fundamentals Analyst" in md
        assert "Executive Summary" in md
        assert "@ResearchBoardJSON" in md

    def test_handles_included(self):
        md = build_ticker_dossier_markdown(
            _ranked(),
            handles={"handles": {"@ResearchBoardJSON": "reports/board.json"}},
        )
        assert "reports/board.json" in md

    def test_no_huge_raw_json(self):
        rec = _ranked()
        rec["huge_blob"] = {"nested": {"x": "y" * 5000}}
        md = build_ticker_dossier_markdown(rec)
        assert '"nested"' not in md
        assert len(md) < 50000

    def test_dry_run_creates_no_pages(self, tmp_path):
        full = tmp_path / "board.json"
        full.write_text(json.dumps({"records": [_ranked()]}), encoding="utf-8")
        result = sync_ticker_research_pages(json_path=full, dry_run=True)
        assert result.dry_run
        assert result.results[0].message.startswith("Would create")
        assert not result.results[0].created

    def test_live_creation_mocked(self, tmp_path):
        full = tmp_path / "board.json"
        full.write_text(json.dumps({"records": [_ranked()]}), encoding="utf-8")
        mock_client = MagicMock()
        mock_client.pages.create.return_value = {"id": "page-123"}
        mock_client.pages.update.return_value = {}
        mock_client.data_sources.query.return_value = {"results": []}

        with patch(
            "src.integrations.notion_ticker_research_pages.load_notion_config",
            return_value=("key", "db"),
        ), patch(
            "src.integrations.notion_ticker_research_pages._create_notion_client",
            return_value=mock_client,
        ), patch(
            "src.integrations.notion_ticker_research_pages.resolve_notion_sync_target",
            return_value=MagicMock(query_kind="database", query_id="db"),
        ), patch(
            "src.integrations.notion_ticker_research_pages._resolve_ticker_pages_parent",
            return_value="parent-1",
        ), patch(
            "src.integrations.notion_ticker_research_pages._find_ticker_page",
            return_value=None,
        ), patch(
            "src.integrations.notion_ticker_research_pages._audit_status_for_ticker",
            return_value="PASS",
        ):
            result = sync_ticker_research_pages(json_path=full, dry_run=False, limit=1)

        assert result.results[0].created
        mock_client.pages.create.assert_called()

    def test_handles_missing_reports_gracefully(self):
        md = build_ticker_dossier_markdown(
            _ranked(),
            handles={"handles": {"@ValidationLab": None}},
        )
        assert "missing" in md

    def test_no_trading_language(self):
        md = build_ticker_dossier_markdown(_ranked())
        assert "buy now" not in md.lower()
        assert "sell now" not in md.lower()
