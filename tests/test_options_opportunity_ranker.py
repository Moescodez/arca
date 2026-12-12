"""Tests for ThesisIQ options opportunity ranker (multi-bucket ROI proxy)."""

from __future__ import annotations

from unittest.mock import patch

from configs.options_research import bucket_for_dte, load_dte_buckets
from src.research.options_dte_policy import evaluate_dte_buckets, format_dte_review_console, run_options_dte_review
from src.research.options_dte_policy import FORBIDDEN_OUTPUT
from src.research.options_opportunity_ranker import (
    format_opportunity_rank_console,
    rank_options_opportunities,
    run_options_opportunity_rank,
)
from src.ui.ticker_research_page import render_ticker_research_page

FIXTURE_LONG = {
    "ticker": "AMD",
    "underlying_price": 130.0,
    "contract_symbol": "AMD260919C00130000",
    "option_type": "call",
    "expiration": "2026-09-19",
    "days_to_expiration": 120,
    "strike": 130.0,
    "bid": 8.0,
    "ask": 8.4,
    "mid": 8.2,
    "volume": 150,
    "open_interest": 800,
    "implied_volatility": 0.45,
    "delta": 0.52,
    "source": "fixture",
    "freshness_status": "current",
}

FIXTURE_WEEKLY = {
    **FIXTURE_LONG,
    "days_to_expiration": 10,
    "expiration": "2026-06-28",
    "contract_symbol": "AMD260628C00130000",
    "bid": 2.5,
    "ask": 2.65,
    "mid": 2.575,
    "volume": 90,
    "open_interest": 600,
}

FIXTURE_DAILY = {
    **FIXTURE_WEEKLY,
    "days_to_expiration": 3,
    "expiration": "2026-06-21",
    "contract_symbol": "AMD260621C00130000",
}

FIXTURE_SWING = {
    **FIXTURE_LONG,
    "days_to_expiration": 45,
    "expiration": "2026-08-02",
    "contract_symbol": "AMD260802C00130000",
}

FIXTURE_SHORT = {
    **FIXTURE_LONG,
    "days_to_expiration": 21,
    "expiration": "2026-07-09",
    "contract_symbol": "AMD260709C00130000",
    "bid": 3.0,
    "ask": 3.15,
    "mid": 3.075,
    "volume": 80,
    "open_interest": 500,
}


def _record(**overrides):
    rec = {
        "ticker": "AMD",
        "current_price": 130.0,
        "trade_bias": "long",
        "data_status": "OK",
        "trend": "bullish",
        "setup_label": "B",
        "next_earnings_date": "2026-12-01",
        "risk_plan": {
            "target_price": 150.0,
            "invalidation_price": 118.0,
            "estimated_rr": 2.0,
            "risk_label": "GOOD_RISK",
        },
        "analyst_reports": {
            "technical": {"technical_bias": "long"},
            "backtest": {"historical_win_rate": 0.55, "sample_size": 20},
        },
    }
    rec.update(overrides)
    return rec


class TestDteBucketsConfig:
    def test_bucket_windows(self):
        buckets = load_dte_buckets()
        assert buckets["daily"]["min"] == 1
        assert buckets["daily"]["max"] == 6
        assert buckets["weekly"]["min"] == 7
        assert buckets["weekly"]["max"] == 14
        assert buckets["short"]["min"] == 15
        assert buckets["long"]["min"] == 90

    def test_bucket_for_dte_mapping(self):
        assert bucket_for_dte(3) == "daily"
        assert bucket_for_dte(10) == "weekly"
        assert bucket_for_dte(21) == "short"
        assert bucket_for_dte(45) == "swing"
        assert bucket_for_dte(120) == "long"


class TestOptionsOpportunityRanker:
    def test_ranks_multiple_buckets(self):
        contracts = [FIXTURE_LONG, FIXTURE_WEEKLY, FIXTURE_SWING, FIXTURE_SHORT]
        with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
            result = rank_options_opportunities("AMD", _record(), contracts=contracts)

        ranked = result.get("ranked_buckets") or []
        assert len(ranked) >= 2
        assert result.get("best_opportunity") is not None
        assert ranked[0].get("relative_rank") == 1
        scores = [r.get("estimated_opportunity_score") for r in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_why_not_other_timeframes_populated(self):
        contracts = [FIXTURE_LONG, FIXTURE_WEEKLY, FIXTURE_SHORT]
        with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 75, "strategy_confidence": "MODERATE"}
            result = rank_options_opportunities("AMD", _record(), contracts=contracts)
        assert isinstance(result.get("why_not_other_timeframes"), list)

    def test_vs_watchlist_comparison(self):
        contracts = [FIXTURE_LONG, FIXTURE_WEEKLY]
        with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 70, "strategy_confidence": "MODERATE"}
            with patch("src.app.ticker_terminal.load_ticker_record") as mock_rec:
                mock_rec.return_value = _record(ticker="NVDA")
                with patch("src.research.ticker_data.load_artifact", return_value=None):
                    result = rank_options_opportunities(
                    "AMD",
                    _record(),
                    contracts=contracts,
                    watchlist_tickers=["NVDA"],
                )
        vw = result.get("vs_watchlist") or {}
        assert vw.get("status") in ("compared", "no_peer_data", "no_watchlist")

    def test_daily_gated_when_weak_thesis(self):
        with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 20, "strategy_confidence": "NO_MATCH"}
            result = rank_options_opportunities("AMD", _record(), contracts=[FIXTURE_DAILY, FIXTURE_LONG])
        buckets = {r.get("dte_bucket") for r in result.get("ranked_buckets") or []}
        assert "daily" not in buckets

    def test_forbidden_language_not_in_console(self):
        contracts = [FIXTURE_LONG]
        with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 70, "strategy_confidence": "MODERATE"}
            result = rank_options_opportunities("AMD", _record(), contracts=contracts)
        text = format_opportunity_rank_console(result).lower()
        for phrase in FORBIDDEN_OUTPUT:
            assert phrase not in text


class TestDteReviewMultiBucket:
    def test_evaluate_dte_buckets_includes_weekly_daily(self):
        contracts = [FIXTURE_DAILY, FIXTURE_WEEKLY, FIXTURE_LONG]
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
            multi = evaluate_dte_buckets("AMD", _record(), contracts=contracts)
        buckets = multi.get("buckets") or {}
        assert "daily" in buckets
        assert "weekly" in buckets
        assert "long" in buckets

    def test_dte_review_console_shows_buckets(self):
        contracts = [FIXTURE_LONG, FIXTURE_WEEKLY]
        with patch("src.data.options_provider.fetch_options_chain") as mock_chain:
            mock_chain.return_value = {"provider_status": "FIXTURE_ONLY", "contracts": contracts, "underlying_price": 130}
            with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
                mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
                result = run_options_dte_review("AMD", include_short=True, include_all_buckets=True, fixture=contracts)
        console = format_dte_review_console(result)
        assert "DTE buckets" in console
        assert "weekly" in console.lower() or "daily" in console.lower() or "long" in console.lower()


class TestOpportunityRankCLI:
    def test_run_with_fixture(self):
        contracts = [FIXTURE_LONG, FIXTURE_WEEKLY]
        with patch("src.data.options_provider.fetch_options_chain") as mock_chain:
            mock_chain.return_value = {"provider_status": "FIXTURE_ONLY", "contracts": contracts, "underlying_price": 130}
            with patch("src.research.options_opportunity_ranker.evaluate_strategy_match") as mock_u:
                mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
                result = run_options_opportunity_rank("AMD", fixture=contracts)
        assert result.get("status") == "ok"
        assert result.get("best_opportunity") is not None


class TestOpportunityRankUI:
    def test_ui_shows_opportunity_ranking(self):
        tab = {
            "source_status": "verified",
            "strategy_label": "MODERATE_RESEARCH_MATCH",
            "preferred_dte_range": "90-365",
            "short_dte_range": "7-30",
            "long_term_candidates": [],
            "short_term_candidates": [],
            "short_term_recommended": False,
            "ranked_buckets": [
                {
                    "dte_bucket": "long",
                    "dte_range": "90-365",
                    "estimated_opportunity_score": 78.5,
                    "liquidity_label": "ACCEPTABLE_LIQUIDITY",
                    "liquidity_score": 65,
                    "relative_rank": 1,
                    "contract": FIXTURE_LONG,
                },
                {
                    "dte_bucket": "weekly",
                    "dte_range": "7-14",
                    "estimated_opportunity_score": 62.0,
                    "liquidity_label": "HIGH_LIQUIDITY",
                    "liquidity_score": 72,
                    "relative_rank": 2,
                    "contract": FIXTURE_WEEKLY,
                },
            ],
            "best_opportunity": {
                "dte_bucket": "long",
                "estimated_opportunity_score": 78.5,
                "contract": FIXTURE_LONG,
            },
            "vs_watchlist": {
                "better_elsewhere": {"ticker": "NVDA", "dte_bucket": "weekly", "estimated_opportunity_score": 82.0},
                "label": "Better opportunity elsewhere (research label): NVDA weekly",
            },
            "why_not_other_timeframes": ["weekly scored lower due to spread friction"],
            "refresh_command": "python main.py options-opportunity-rank --ticker AMD",
            "disclaimer": "Research-only",
        }
        html = render_ticker_research_page(
            {
                "ticker": "AMD",
                "data_loaded": True,
                "active_tab": "options_research",
                "overview": {"current_price": 130},
                "options_research": tab,
                "company": {},
                "technicals": {},
                "patterns": {},
                "chart": {},
                "strategy_backtest": {},
                "risk_plan": {},
                "news_catalysts": {},
                "earnings_intel": {},
                "analysts": {},
                "ai_thesis": {},
                "journal": {},
            }
        )
        assert "Opportunity ranking" in html
        assert "Best opportunity on this ticker" in html
        assert "Better opportunity elsewhere" in html
        assert "weekly" in html.lower()


def test_score_v2_counts_total_once_and_survives_missing_delta():
    """v1 summed 'total' with its parts (score doubled, clipped at 100) and crashed on delta='missing' (2026-11-13)."""
    from src.research import options_opportunity_ranker as R
    c = {"delta": "missing", "liquidity_score": 60, "spread_pct": 4, "implied_volatility": 0.2}
    parts = R._score_breakdown(c, {}, "long", 70, 50, 0)
    assert R._opportunity_score(c, {}, "long", 70, 50, 0) == round(parts["total"], 1)
    assert any("0.45 placeholder" in a for a in R._score_assumptions(c))
    assert R._score_assumptions({"delta": 0.5, "spread_pct": 3, "freshness_status": "current"}) == []


def test_provider_labels_quotes_from_session_and_quality_not_fetch_time():
    from datetime import datetime, timezone
    from src.data.options_provider import quote_quality
    open_t = datetime(2026, 11, 16, 15, 0, tzinfo=timezone.utc)    # Monday 10:00 ET
    closed_t = datetime(2026, 11, 13, 21, 30, tzinfo=timezone.utc)  # Friday 16:30 ET
    assert quote_quality(1.0, 1.1, now=open_t)["freshness_status"] == "current"
    assert quote_quality(1.0, 1.1, now=closed_t)["freshness_status"] == "closing_snapshot"
    crossed = quote_quality(6.85, 6.75, now=open_t)
    assert crossed["freshness_status"] == "stale" and "crossed" in crossed["flags"]
    assert quote_quality(0, 0, mid_from_last=True, now=open_t)["freshness_status"] == "stale"
    assert "locked" in quote_quality(8.05, 8.05, now=open_t)["flags"]
