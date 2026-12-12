"""Tests for ThesisIQ dual-track options DTE policy."""

from __future__ import annotations

from unittest.mock import patch

from src.app.ticker_terminal import assert_research_language
from src.research.options_dte_policy import (
    FORBIDDEN_OUTPUT,
    evaluate_options_dte_fit,
    format_dte_review_console,
    run_options_dte_review,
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

FIXTURE_LEAPS = {**FIXTURE_LONG, "days_to_expiration": 200, "expiration": "2026-12-19", "contract_symbol": "AMD261219C00130000"}

FIXTURE_SHORT_GOOD = {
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

FIXTURE_SHORT_BAD_SPREAD = {
    **FIXTURE_SHORT_GOOD,
    "bid": 1.0,
    "ask": 4.0,
    "mid": 2.5,
    "volume": 5,
    "open_interest": 30,
}

FIXTURE_0DTE = {**FIXTURE_SHORT_GOOD, "days_to_expiration": 0, "expiration": "2026-06-18"}


def _record(**overrides):
    rec = {
        "ticker": "AMD",
        "current_price": 130.0,
        "trade_bias": "long",
        "data_status": "OK",
        "trend": "bullish",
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


class TestOptionsDtePolicyGates:
    def test_long_term_candidates_from_swing_and_leaps(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 70, "strategy_confidence": "MODERATE"}
            result = evaluate_options_dte_fit(
                "AMD",
                _record(),
                contracts=[FIXTURE_LONG, FIXTURE_LEAPS, FIXTURE_SHORT_GOOD],
                include_short=True,
            )
        long = result.get("long_term_candidates") or []
        assert len(long) >= 1
        labels = {c.get("research_dte_label") for c in long}
        assert "long_term_research_candidate" in labels or "leaps_research_candidate" in labels

    def test_short_dte_blocked_on_bad_liquidity(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 70, "strategy_confidence": "MODERATE"}
            result = evaluate_options_dte_fit(
                "AMD",
                _record(),
                contracts=[FIXTURE_LONG, FIXTURE_SHORT_BAD_SPREAD],
                include_short=True,
            )
        assert result.get("short_term_recommended") is False
        assert result.get("short_term_candidates") == []
        assert any("spread" in r or "liquidity" in r or "open_interest" in r for r in result.get("rejection_reasons") or [])

    def test_short_dte_allowed_when_gates_pass(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
            result = evaluate_options_dte_fit(
                "AMD",
                _record(),
                contracts=[FIXTURE_LONG, FIXTURE_SHORT_GOOD],
                include_short=True,
            )
        assert result.get("short_term_recommended") is True
        assert len(result.get("short_term_candidates") or []) >= 1
        assert result.get("short_term_badge") == "worth_manual_review"

    def test_0dte_blocked_by_default(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 80, "strategy_confidence": "STRONG"}
            result = evaluate_options_dte_fit(
                "AMD",
                _record(),
                contracts=[FIXTURE_0DTE],
                include_short=True,
            )
        assert result.get("short_term_recommended") is False
        assert "0dte_or_sub_min_dte_blocked" in (result.get("rejection_reasons") or [])

    def test_weak_thesis_blocks_short_track(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 20, "strategy_confidence": "NO_MATCH"}
            result = evaluate_options_dte_fit(
                "AMD",
                _record(),
                contracts=[FIXTURE_SHORT_GOOD],
                include_short=True,
            )
        assert result.get("short_term_recommended") is False
        assert "underlying_thesis_too_weak_for_short_dte" in (result.get("rejection_reasons") or [])

    def test_include_short_false_skips_short_track(self):
        result = evaluate_options_dte_fit(
            "AMD",
            _record(),
            contracts=[FIXTURE_SHORT_GOOD],
            include_short=False,
        )
        assert "short_dte_track_disabled" in (result.get("rejection_reasons") or [])


class TestOptionsDteForbiddenLanguage:
    def test_forbidden_phrases_not_in_output(self):
        with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
            mock_u.return_value = {"strategy_match_score": 70, "strategy_confidence": "MODERATE"}
            result = evaluate_options_dte_fit("AMD", _record(), contracts=[FIXTURE_LONG], include_short=False)
        text = format_dte_review_console(result).lower()
        for phrase in FORBIDDEN_OUTPUT:
            assert phrase not in text

    def test_ui_research_language(self):
        tab = {
            "source_status": "verified",
            "strategy_label": "MODERATE_RESEARCH_MATCH",
            "preferred_dte_range": "90-365",
            "short_dte_range": "7-30",
            "long_term_candidates": [{**FIXTURE_LONG, "research_dte_label": "long_term_research_candidate", "liquidity_label": "ACCEPTABLE_LIQUIDITY", "liquidity_score": 65, "options_strategy_match_score": 62}],
            "short_term_candidates": [],
            "short_term_recommended": False,
            "short_term_badge": "does_not_meet_short_dte_gates",
            "short_dte_rejection_reasons": ["liquidity_gate_failed"],
            "refresh_command": "python main.py options-research --ticker AMD --include-short-dte",
            "disclaimer": "Options Research Candidate — research-only",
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
        assert "Long-term research" in html
        assert "Short-term" in html
        assert assert_research_language(html)


class TestOptionsDteReviewCLI:
    def test_run_dte_review_with_fixture(self):
        contracts = [FIXTURE_LONG, FIXTURE_SHORT_GOOD]
        with patch("src.data.options_provider.fetch_options_chain") as mock_chain:
            mock_chain.return_value = {"provider_status": "FIXTURE_ONLY", "contracts": contracts, "underlying_price": 130}
            with patch("src.research.options_dte_policy.evaluate_strategy_match") as mock_u:
                mock_u.return_value = {"strategy_match_score": 72, "strategy_confidence": "MODERATE"}
                result = run_options_dte_review("AMD", include_short=True, fixture=contracts)
        assert result.get("status") == "ok"
        console = format_dte_review_console(result)
        assert "research-only" in console.lower()
        assert "Long-term" in console
