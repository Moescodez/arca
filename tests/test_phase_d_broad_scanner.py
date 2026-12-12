"""Phase D — broad universe scanner and continuation category tests."""

from __future__ import annotations

from configs.opportunity_universes import (
    CATEGORY_BEARISH_CONTINUATION,
    CATEGORY_BULLISH_CONTINUATION,
    EXCEL_SHEET_ORDER,
    build_default_opportunity_tickers,
    get_opportunity_universe,
)
from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.grouping import build_grouped_opportunities
from src.opportunity.scoring import rank_opportunities
from src.opportunity.setup_style import classify_setup_style_category, enrich_setup_style
from src.output.excel_reporter import SOXLExcelReporter


def _base(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "primary_trend": "bullish",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "rules_metadata": {"phase_aligned": True, "reversal_setup": False, "counter_trend": False},
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
    }
    rec.update(overrides)
    return rec


class TestSetupStyleCategories:
    def test_bullish_continuation_classification(self):
        rec = _base(trade_bias="long", primary_trend="bullish")
        assert classify_setup_style_category(rec) == CATEGORY_BULLISH_CONTINUATION

    def test_bearish_continuation_classification(self):
        rec = _base(trade_bias="short", primary_trend="bearish")
        assert classify_setup_style_category(rec) == CATEGORY_BEARISH_CONTINUATION

    def test_reversal_excluded_from_continuation(self):
        rec = _base(rules_metadata={"reversal_setup": True, "counter_trend": False})
        assert classify_setup_style_category(rec) is None

    def test_continuation_in_grouped_output(self):
        bull = enrich_opportunity_metadata(
            _base(ticker="NVDA"),
            universe_key="ai_semiconductors",
            universe_label="AI",
            default_category="AI & Semiconductors",
        )
        bear = enrich_opportunity_metadata(
            _base(ticker="XOM", trade_bias="short", primary_trend="bearish"),
            universe_key="energy",
            universe_label="Energy",
            default_category="Energy",
        )
        payload = build_grouped_opportunities(rank_opportunities([bull, bear]))
        grouped = payload["grouped_opportunities"]
        assert any(r["ticker"] == "NVDA" for r in grouped[CATEGORY_BULLISH_CONTINUATION])
        assert any(r["ticker"] == "XOM" for r in grouped[CATEGORY_BEARISH_CONTINUATION])

    def test_enrich_setup_style_merges_categories(self):
        rec = enrich_opportunity_metadata(
            _base(),
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        updates = enrich_setup_style(rec)
        assert updates["setup_style_category"] == CATEGORY_BULLISH_CONTINUATION
        assert CATEGORY_BULLISH_CONTINUATION in updates["categories"]


class TestBroadOpportunityScan:
    def test_opportunity_scan_universe_is_broad(self):
        uni = get_opportunity_universe("opportunity_scan")
        tickers = set(uni.tickers)
        assert "NVDA" in tickers
        assert "UNH" in tickers
        assert "XOM" in tickers
        assert "PG" in tickers
        assert len(tickers) >= 40

    def test_default_tickers_include_multiple_sectors(self):
        tickers = set(build_default_opportunity_tickers())
        assert "JNJ" in tickers
        assert "NEE" in tickers
        assert "AMT" in tickers

    def test_custom_universe_scan_config(self):
        uni = get_opportunity_universe(
            "custom",
            custom_tickers=["PLTR", "AMD", "NVDA", "SOXL", "UNH", "COIN", "TSLA"],
        )
        assert uni.tickers == ("PLTR", "AMD", "NVDA", "SOXL", "UNH", "COIN", "TSLA")

    def test_excel_includes_continuation_tabs(self, tmp_path):
        reporter = SOXLExcelReporter()
        reporter.output_dir = str(tmp_path)
        rec = enrich_opportunity_metadata(
            _base(),
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        ranked = rank_opportunities([rec])[0]
        payload = build_grouped_opportunities([ranked])
        path = reporter.generate_category_workbook(
            [ranked], payload, universe_key="custom", universe_label="Custom"
        )
        import openpyxl

        wb = openpyxl.load_workbook(path)
        expected = [name for name, _ in EXCEL_SHEET_ORDER]
        for name in expected:
            assert name in wb.sheetnames
        assert "Bullish Continuation" in wb.sheetnames
        assert "Bearish Continuation" in wb.sheetnames
