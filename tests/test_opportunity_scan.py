"""Phase 16 — multi-universe opportunity scanner tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from configs.opportunity_universes import (
    EXCEL_SHEET_ORDER,
    OPPORTUNITY_UNIVERSE_KEYS,
    get_opportunity_universe,
    get_ticker_profile,
)
from src.backtest.accuracy_lookup import AccuracyLookup
from src.journal.backtest_context import enrich_record_with_backtest_context
from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.scoring import compute_opportunity_score, rank_opportunities
from src.opportunity.tiers import build_opportunity_tiers, is_trade_ready
from src.output.excel_reporter import SOXLExcelReporter


def _base_record(**overrides):
    rec = {
        "ticker": "NVDA",
        "setup_label": "B",
        "trade_bias": "long",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "data_confidence_score": 80,
        "risk_plan": {"rr_quality": "GOOD", "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "historical_false_breakout_rate": 30.0,
        "backtest_context_available": True,
    }
    rec.update(overrides)
    return rec


class TestUniverseConfig:
    def test_universe_config_loads(self):
        uni = get_opportunity_universe("ai_semiconductors")
        assert uni.key == "ai_semiconductors"
        assert "NVDA" in uni.tickers
        assert uni.label

    def test_all_universe_keys_exist(self):
        for key in OPPORTUNITY_UNIVERSE_KEYS:
            if key == "custom":
                continue
            uni = get_opportunity_universe(key)
            assert len(uni.tickers) >= 1

    def test_custom_tickers_work(self):
        uni = get_opportunity_universe("custom", custom_tickers=["pltr", "AMD", "NVDA"])
        assert uni.tickers == ("PLTR", "AMD", "NVDA")

    def test_custom_requires_tickers(self):
        with pytest.raises(ValueError, match="Custom universe requires"):
            get_opportunity_universe("custom")


class TestCategoryMapping:
    def test_category_mapping_nvda(self):
        rec = enrich_opportunity_metadata(
            _base_record(ticker="NVDA"),
            universe_key="ai_semiconductors",
            universe_label="AI & Semiconductors",
            default_category="AI & Semiconductors",
        )
        assert rec["sector"] == "Technology"
        assert "AI & Semiconductors" in rec["theme"]
        assert rec["category"] == "AI & Semiconductors"
        assert rec["universe"] == "ai_semiconductors"

    def test_category_mapping_soxl(self):
        profile = get_ticker_profile("SOXL")
        assert profile["sector"] == "Semiconductors"
        assert "ETFs & Leveraged ETFs" in profile["themes"]

    def test_category_mapping_tsla(self):
        rec = enrich_opportunity_metadata(
            _base_record(ticker="TSLA"),
            universe_key="high_beta_momentum",
            universe_label="High-Beta / Momentum",
            default_category="High-Beta / Momentum",
        )
        assert rec["sector"] == "Consumer Discretionary"
        assert "High-Beta / Momentum" in rec["theme"]


class TestOpportunityScore:
    def test_opportunity_score_ranks_correctly(self):
        high = _base_record(ticker="NVDA", setup_label="A")
        low = _base_record(
            ticker="INTC",
            setup_label="No Trade",
            trade_allowed=False,
            data_status="BAD_DATA",
            risk_status="BAD_RISK",
            historical_dependability_label="AVOID",
            avoid_label="AVOID",
            backtest_warning="AVOID",
        )
        for rec in (high, low):
            enrich_opportunity_metadata(
                rec,
                universe_key="ai_semiconductors",
                universe_label="AI",
                default_category="AI & Semiconductors",
            )
        ranked = rank_opportunities([low, high])
        assert ranked[0]["ticker"] == "NVDA"
        assert ranked[0]["opportunity_rank"] == 1
        assert ranked[0]["opportunity_score"] > ranked[1]["opportunity_score"]

    def test_score_bounded(self):
        score = compute_opportunity_score(_base_record())
        assert 0 <= score <= 100


class TestGrouping:
    def test_grouped_json_is_created(self):
        records = []
        for ticker in ("NVDA", "SOXL", "UNH"):
            rec = enrich_opportunity_metadata(
                _base_record(ticker=ticker),
                universe_key="custom",
                universe_label="Custom",
                default_category="Custom Watchlist",
            )
            rec["opportunity_score"] = compute_opportunity_score(rec)
            records.append(rec)
        ranked = rank_opportunities(records)
        payload = build_grouped_opportunities(ranked)
        assert "grouped_opportunities" in payload
        assert "trade_ready_opportunities" in payload
        assert "watchlist_candidates" in payload
        assert "blocked_interesting" in payload
        assert "avoid_weak_setups" in payload
        assert "top_opportunities" in payload
        assert isinstance(payload["grouped_opportunities"], dict)


class TestExcelSheets:
    def test_excel_sheet_names_are_generated(self, tmp_path):
        reporter = SOXLExcelReporter()
        reporter.output_dir = str(tmp_path)
        rec = enrich_opportunity_metadata(
            _base_record(),
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        rec = rank_opportunities([rec])[0]
        payload = build_grouped_opportunities([rec])
        path = reporter.generate_category_workbook(
            [rec], payload, universe_key="custom", universe_label="Custom"
        )
        import openpyxl

        wb = openpyxl.load_workbook(path)
        sheet_names = wb.sheetnames
        expected = [name for name, _ in EXCEL_SHEET_ORDER]
        for name in expected:
            assert name in sheet_names


class TestNoReportFallback:
    def test_no_backtest_report_fallback_does_not_crash(self):
        lookup = AccuracyLookup(None)
        rec = _base_record()
        with patch(
            "src.journal.strategy_backtest_handoff.apply_strategy_backtest_handoff",
            side_effect=lambda record: record,
        ):
            enrich_record_with_backtest_context(rec, lookup=lookup, patterns=[], indicators=MagicMock())
        enrich_opportunity_metadata(
            rec,
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        rec["opportunity_score"] = compute_opportunity_score(rec)
        payload = build_grouped_opportunities([rec])
        assert rec["backtest_context_available"] is False
        assert payload["grouped_opportunities"]

    def test_avoid_label_in_grouping(self):
        rec = _base_record(
            historical_dependability_label="AVOID",
            backtest_warning="AVOID",
            avoid_label="AVOID",
            setup_label="C",
        )
        enrich_opportunity_metadata(
            rec,
            universe_key="ai_semiconductors",
            universe_label="AI",
            default_category="AI & Semiconductors",
        )
        rec = rank_opportunities([rec])[0]
        payload = build_grouped_opportunities([rec])
        avoid_rows = payload["grouped_opportunities"].get("Avoid / Weak Setups") or []
        assert any(r["ticker"] == "NVDA" for r in avoid_rows)


class TestOpportunityTiers161:
    def test_bad_risk_not_trade_ready(self):
        rec = _base_record(risk_status="BAD_RISK", trade_allowed=False)
        assert not is_trade_ready(rec)
        tiers = build_opportunity_tiers(rank_opportunities([rec]))
        trade_tickers = [r["ticker"] for r in tiers["trade_ready_opportunities"]]
        assert "NVDA" not in trade_tickers

    def test_trade_allowed_false_not_trade_ready(self):
        rec = _base_record(trade_allowed=False, setup_label="A")
        assert not is_trade_ready(rec)
        tiers = build_opportunity_tiers(rank_opportunities([rec]))
        assert all(r["ticker"] != "NVDA" for r in tiers["trade_ready_opportunities"])

    def test_avoid_backtest_penalizes_score(self):
        good = compute_opportunity_score(_base_record())
        bad = compute_opportunity_score(
            _base_record(
                historical_dependability_label="AVOID",
                backtest_warning="AVOID",
                avoid_label="AVOID",
            )
        )
        assert bad < good

    def test_watchlist_candidates_show_useful_ideas(self):
        rec = _base_record(
            ticker="AMD",
            setup_label="C",
            trade_allowed=False,
            risk_status="WARNING",
        )
        enrich_opportunity_metadata(
            rec,
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        ranked = rank_opportunities([rec])
        payload = build_grouped_opportunities(ranked)
        watch = payload["watchlist_candidates"]
        assert any(r["ticker"] == "AMD" for r in watch)

    def test_blocked_interesting_for_ab_not_allowed(self):
        rec = _base_record(
            ticker="SOXL",
            setup_label="A",
            trade_allowed=False,
            risk_status="OK",
            block_reasons=["R/R below minimum"],
        )
        enrich_opportunity_metadata(
            rec,
            universe_key="custom",
            universe_label="Custom",
            default_category="ETFs & Leveraged ETFs",
        )
        payload = build_grouped_opportunities(rank_opportunities([rec]))
        blocked = payload["blocked_interesting"]
        assert any(r["ticker"] == "SOXL" for r in blocked)
        assert "SOXL" not in [r["ticker"] for r in payload["trade_ready_opportunities"]]

    def test_no_trade_ready_shows_none_in_console(self):
        rec = _base_record(trade_allowed=False, setup_label="B", risk_status="BAD_RISK")
        enrich_opportunity_metadata(
            rec,
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        watch = _base_record(
            ticker="AMD",
            setup_label="C",
            trade_allowed=False,
        )
        enrich_opportunity_metadata(
            watch,
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        payload = build_grouped_opportunities(rank_opportunities([rec, watch]))
        text = format_grouped_console(payload)
        assert "Top High-Quality Candidates: none" in text
        assert "Top Strong Watchlist Candidates:" in text
        assert "AMD" in text

    def test_trade_ready_in_tier_list(self):
        rec = _base_record(setup_label="A", trade_allowed=True)
        enrich_opportunity_metadata(
            rec,
            universe_key="custom",
            universe_label="Custom",
            default_category="Custom Watchlist",
        )
        payload = build_grouped_opportunities(rank_opportunities([rec]))
        assert any(r["ticker"] == "NVDA" for r in payload["trade_ready_opportunities"])
