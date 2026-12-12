"""Phase P1 — PLTR Driver Universe."""

from __future__ import annotations

import inspect
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configs.opportunity_universes import (
    CATEGORY_PLTR_DRIVERS,
    OPPORTUNITY_UNIVERSE_KEYS,
    PLTR_DRIVER_GROUPS,
    PLTR_DRIVER_PURPOSE,
    PLTR_DRIVER_THEME_TAGS,
    PLTR_DRIVER_TICKER_THEMES,
    UNIVERSE_TICKERS,
    get_opportunity_universe,
    get_pltr_driver_themes_for_ticker,
)
from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.scoring import rank_opportunities


PLTR_DRIVER_TICKERS = ("ORCL", "MSFT", "AMZN", "ACN", "BAH", "LDOS", "SAIC", "LMT", "HCA")


class TestPltrDriversUniverseConfig:
    def test_pltr_drivers_universe_exists(self):
        assert "pltr_drivers" in OPPORTUNITY_UNIVERSE_KEYS

    def test_all_tickers_included(self):
        tickers = list(UNIVERSE_TICKERS["pltr_drivers"])
        assert set(tickers) == set(PLTR_DRIVER_TICKERS)
        assert len(tickers) == len(PLTR_DRIVER_TICKERS)

    def test_category_metadata_exists(self):
        uni = get_opportunity_universe("pltr_drivers")
        assert uni.label == "PLTR Driver Universe"
        assert uni.default_category == CATEGORY_PLTR_DRIVERS
        assert uni.purpose == PLTR_DRIVER_PURPOSE
        assert uni.universe_theme_tags == PLTR_DRIVER_THEME_TAGS
        assert len(uni.groups) == len(PLTR_DRIVER_GROUPS)

    def test_groups_cover_all_tickers(self):
        grouped = set()
        for group in PLTR_DRIVER_GROUPS:
            grouped.update(group["tickers"])
        assert grouped == set(PLTR_DRIVER_TICKERS)

    def test_theme_tags_per_ticker(self):
        assert get_pltr_driver_themes_for_ticker("ORCL") == ["Cloud Infrastructure"]
        assert "Enterprise AI Implementation" in get_pltr_driver_themes_for_ticker("BAH")
        assert "Defense / Government AI" in get_pltr_driver_themes_for_ticker("BAH")
        assert get_pltr_driver_themes_for_ticker("HCA") == ["Healthcare Expansion"]
        assert PLTR_DRIVER_TICKER_THEMES["MSFT"] == ["Cloud Infrastructure"]


class TestPltrDriversCategoryMapping:
    def test_enrich_uses_pltr_driver_themes(self):
        rec = enrich_opportunity_metadata(
            {"ticker": "BAH"},
            universe_key="pltr_drivers",
            universe_label="PLTR Driver Universe",
            default_category=CATEGORY_PLTR_DRIVERS,
        )
        assert rec["category"] == CATEGORY_PLTR_DRIVERS
        assert rec["universe"] == "pltr_drivers"
        assert "Enterprise AI Implementation" in rec["theme"]
        assert "Defense / Government AI" in rec["theme"]


class TestPltrDriversNoScoringChanges:
    def test_rank_opportunities_signature_unchanged(self):
        from src.opportunity import scoring

        sig = inspect.signature(scoring.rank_opportunities)
        assert "records" in sig.parameters

    def test_rank_order_unchanged_for_same_input(self):
        base = {
            "ticker": "ORCL",
            "setup_label": "B",
            "trade_bias": "long",
            "data_status": "OK",
            "risk_status": "OK",
            "trade_allowed": True,
            "watchlist_score": 55,
            "options_opportunity_score": 40,
            "opportunity_score": 50,
        }
        ranked = rank_opportunities([dict(base), dict(base, ticker="MSFT", opportunity_score=60)])
        assert ranked[0]["ticker"] == "MSFT"


class TestPltrDriversScanRuns:
    @patch("src.app.opportunity_scan.OpportunityScanner.run")
    def test_scan_universe_pltr_drivers_invokes_scanner(self, mock_run):
        from src.app.opportunity_scan import scan_opportunity_universe

        mock_run.return_value = {"journal_records": []}
        scan_opportunity_universe("pltr_drivers")
        mock_run.assert_called_once()

    def test_cli_lists_pltr_drivers(self):
        import main

        src = inspect.getsource(main.run_scan_universe)
        assert "OPPORTUNITY_UNIVERSE_KEYS" in src
