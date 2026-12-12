"""TERMINAL-3 — options research intelligence tests."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from src.app.ticker_terminal import assert_research_language, build_ticker_page_payload
from src.research.options_chain import build_options_tab_payload, run_options_research
from src.research.options_liquidity import score_contract_liquidity
from src.research.options_strategy_match import evaluate_options_strategy_match
from src.research.options_universe import options_universe_scan
from src.ui.ticker_research_page import render_ticker_research_page

FIXTURE_CONTRACT = {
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
    "last": 8.2,
    "volume": 150,
    "open_interest": 800,
    "implied_volatility": 0.45,
    "delta": 0.52,
    "gamma": "missing",
    "theta": -0.05,
    "vega": "missing",
    "source": "fixture",
    "source_timestamp": "2026-06-15T00:00:00+00:00",
    "freshness_status": "current",
    "data_quality": "verified",
}


def _sample_record(**overrides):
    rec = {
        "ticker": "AMD",
        "current_price": 130.0,
        "trade_bias": "long",
        "data_status": "OK",
        "trend": "bullish",
        "research_classification": "Research Candidate",
        "next_earnings_date": "2026-08-01",
        "risk_plan": {
            "target_price": 150.0,
            "invalidation_price": 118.0,
            "estimated_rr": 2.0,
            "risk_label": "GOOD_RISK",
        },
        "analyst_reports": {
            "technical": {"technical_bias": "long"},
            "backtest": {"historical_win_rate": 0.55, "sample_size": 20},
            "fundamentals": {"analyst_price_target": 160.0},
        },
    }
    rec.update(overrides)
    return rec


class TestOptionsMissingData:
    def test_options_chain_missing_no_crash(self):
        with patch("src.research.options_chain.fetch_options_chain", return_value={"provider_status": "NOT_AVAILABLE", "contracts": [], "message": "missing"}):
            result = run_options_research("AMD", persist=False)
        assert result.get("status") == "missing"
        assert result.get("load_command")

    def test_options_tab_missing_renders(self):
        with patch("src.research.options_chain.load_artifact", return_value=None):
            tab = build_options_tab_payload("AMD")
        html = render_ticker_research_page(
            {
                "ticker": "AMD",
                "data_loaded": True,
                "active_tab": "options_research",
                "overview": {"current_price": 130, "final_research_status": "Watchlist"},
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
        assert "Options data not loaded" in html
        assert assert_research_language(html)


class TestOptionsLiquidity:
    def test_wide_spread_blocks(self):
        c = {**FIXTURE_CONTRACT, "bid": 1.0, "ask": 5.0, "mid": 3.0, "open_interest": 50, "volume": 5}
        scored = score_contract_liquidity(c)
        assert "spread_too_wide" in scored.get("liquidity_reasons", [])
        assert scored.get("liquidity_label") in ("THIN_LIQUIDITY", "AVOID_RESEARCH", "INSUFFICIENT_DATA")

    def test_low_oi_penalized(self):
        c = {**FIXTURE_CONTRACT, "open_interest": 10, "volume": 2}
        scored = score_contract_liquidity(c)
        assert "low_open_interest" in scored.get("liquidity_reasons", [])


class TestOptionsStrategyMatch:
    def test_weak_thesis_blocks(self):
        rec = _sample_record(data_status="BAD_DATA", trend="strong_bearish", trade_bias="watch")
        with patch("src.research.options_strategy_match.evaluate_strategy_match", return_value={"strategy_match_score": 20, "strategy_confidence": "NO_MATCH"}):
            result = evaluate_options_strategy_match(rec, [FIXTURE_CONTRACT])
        assert result.get("strategy_label") == "NO_VALID_OPTIONS_RESEARCH"
        assert result.get("blocker_reason") == "weak_underlying_thesis"

    def test_dte_preference_applied(self):
        short = {**FIXTURE_CONTRACT, "days_to_expiration": 14, "expiration": "2026-06-29"}
        rec = _sample_record()
        result = evaluate_options_strategy_match(rec, [short, FIXTURE_CONTRACT], min_dte=90, max_dte=180)
        best = result.get("best_contracts_by_research_quality") or []
        assert all(c.get("days_to_expiration", 0) >= 90 for c in best)

    def test_analyst_target_separation(self):
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            payload = build_ticker_page_payload("AMD")
        assert payload.get("analysts", {}).get("analyst_target_not_system_target") is True


class TestOptionsTabAndUniverse:
    def test_options_tab_with_fixture(self):
        tab = {
            "source_status": "verified",
            "strategy_label": "MODERATE_RESEARCH_MATCH",
            "options_strategy_match_score": 62,
            "preferred_dte_range": "90-180",
            "best_research_contracts": [{**FIXTURE_CONTRACT, "liquidity_label": "ACCEPTABLE_LIQUIDITY", "liquidity_score": 65, "options_strategy_match_score": 62}],
            "rejected_contracts": [],
            "data_gaps": [],
            "refresh_command": "python main.py options-research --ticker AMD",
            "disclaimer": "Options Research Candidate — research-only",
        }
        html = render_ticker_research_page(
            {"ticker": "AMD", "data_loaded": True, "active_tab": "options_research", "overview": {"current_price": 130}, "options_research": tab, "company": {}, "technicals": {}, "patterns": {}, "chart": {}, "strategy_backtest": {}, "risk_plan": {}, "news_catalysts": {}, "earnings_intel": {}, "analysts": {}, "ai_thesis": {}, "journal": {}}
        )
        assert "MODERATE_RESEARCH_MATCH" in html or "Best research contracts" in html
        assert assert_research_language(html)

    def test_universe_scan_safe_batch(self, monkeypatch):
        monkeypatch.setattr(
            "src.research.options_universe.run_options_research",
            lambda sym, **kw: {"status": "missing", "strategy_match": {"strategy_label": "NO_VALID_OPTIONS_RESEARCH"}},
        )
        with patch("src.app.ticker_terminal.load_ticker_record", return_value=_sample_record()):
            with patch("src.research.options_universe.time.sleep"):
                result = options_universe_scan("core_watchlist", safe=True)
        assert result["tickers_scanned"] <= 25

    def test_no_broker_execution_imports(self):
        import src.research.options_chain as oc
        import src.research.options_strategy_match as osm

        text = open(oc.__file__).read() + open(osm.__file__).read()
        for bad in ("place_order", "robinhood", "execute_trade", "buy now"):
            assert bad not in text.lower()

    def test_ticker_route_options_tab(self):
        with patch("src.app.ticker_terminal.build_ticker_page_payload") as mock:
            mock.return_value = {
                "ticker": "AMD",
                "data_loaded": True,
                "active_tab": "options_research",
                "overview": {"current_price": 130},
                "options_research": {"source_status": "missing", "message": "Options chain data is not loaded"},
                "tabs": ["options_research"],
            }
            from src.webhook_server import app

            resp = TestClient(app).get("/research/ticker/AMD?tab=options_research")
            assert resp.status_code == 200
