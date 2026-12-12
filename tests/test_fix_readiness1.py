"""Tests for FIX-READINESS1 dashboard readiness."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from src.processors.indicators import IndicatorSnapshot
from src.processors.price_sanity import validate_ticker_price
from src.research.actionable_blockers import build_actionable_blocker_summary, explain_blocker
from src.research.manual_review import build_manual_review_item
from src.research.market_context_panel import build_market_context_panel
from src.research.readiness_score import _score_label
from src.research.watchlist_candidates import classify_candidate_tier


def test_market_context_missing_shows_reason_not_unknown():
    panel = build_market_context_panel(None)
    assert panel["spy_trend"] == "missing"
    assert panel["spy_detail"]["explanation"]
    assert panel["spy_detail"]["next_command"]
    assert "refresh-market-context" in panel["next_command"]


def test_market_context_ok_when_cache_has_trends():
    panel = build_market_context_panel(
        {"spy_trend": "bullish", "qqq_trend": "neutral", "vix_regime": "moderate", "generated_at": "2026-06-09"}
    )
    assert panel["spy_trend"] == "bullish"
    assert panel["overall_status"] == "ok"


def test_intraday_close_mismatch_warning_not_bad_data():
    dates = pd.date_range("2026-01-01", periods=30, freq="D")
    df = pd.DataFrame(
        {
            "Open": [100.0] * 30,
            "High": [101.0] * 30,
            "Low": [99.0] * 30,
            "Close": [100.0] * 29 + [100.0],
            "Volume": [1_000_000] * 30,
        },
        index=dates,
    )
    indicators = IndicatorSnapshot(
        ticker="TEST",
        timeframe="1D",
        price=103.0,
        ema_20=100.0,
        ema_50=99.0,
        ema_200=95.0,
        rsi=55.0,
        rsi_divergence="none",
        macd=0.1,
        macd_signal=0.0,
        macd_hist=0.1,
        vwap=100.0,
        atr=2.0,
        bollinger_pct=0.5,
        stoch_k=50.0,
        stoch_d=50.0,
        obv=1.0,
        obv_trend="flat",
        ichimoku_cloud="above_cloud",
        fib_38_2=100.0,
        fib_50=100.0,
        fib_61_8=100.0,
        pivot_s1=99.0,
        pivot_r1=101.0,
        keltner_upper=102.0,
        keltner_lower=98.0,
        trend="bullish",
        trend_strength=0.6,
        volume_regime="normal",
        support=99.0,
        resistance=101.0,
        date="2026-01-30",
    )
    gate = validate_ticker_price(df, indicators, ticker="TEST")
    assert gate.status in ("OK", "WARNING")
    assert gate.status != "BAD_DATA"


def test_null_price_stays_bad_data():
    df = pd.DataFrame()
    indicators = IndicatorSnapshot(
        ticker="BAD",
        timeframe="1D",
        price=0.0,
        ema_20=0.0,
        ema_50=0.0,
        ema_200=0.0,
        rsi=0.0,
        rsi_divergence="none",
        macd=0.0,
        macd_signal=0.0,
        macd_hist=0.0,
        vwap=0.0,
        atr=0.0,
        bollinger_pct=0.0,
        stoch_k=0.0,
        stoch_d=0.0,
        obv=0.0,
        obv_trend="flat",
        ichimoku_cloud="in_cloud",
        fib_38_2=0.0,
        fib_50=0.0,
        fib_61_8=0.0,
        pivot_s1=0.0,
        pivot_r1=0.0,
        keltner_upper=0.0,
        keltner_lower=0.0,
        trend="neutral",
        trend_strength=0.0,
        volume_regime="low",
        support=0.0,
        resistance=0.0,
        date="N/A",
    )
    gate = validate_ticker_price(df, indicators, ticker="BAD")
    assert gate.status == "BAD_DATA"


def test_watchlist_tier_for_researchable_not_top5():
    record = {
        "ticker": "PLTR",
        "data_status": "OK",
        "evidence_completeness_label": "Partial",
        "historical_dependability_label": "INSUFFICIENT",
        "risk_plan": {},
    }
    with patch("src.research.watchlist_candidates._company_research_exists", return_value=True):
        tier = classify_candidate_tier(record, top5_tickers=set())
    assert tier["tier"] == "Watchlist Candidate"


def test_enrichment_clears_false_bad_data():
    import pandas as pd
    from src.data.datafill.enrichment_bridge import enrich_record_from_datafill

    dates = pd.date_range("2026-01-01", periods=60, freq="D")
    df = pd.DataFrame(
        {
            "Open": [100.0] * 60,
            "High": [101.0] * 60,
            "Low": [99.0] * 60,
            "Close": [100.0] * 60,
            "Volume": [1_000_000] * 60,
        },
        index=dates,
    )
    record = {
        "ticker": "PLTR",
        "data_status": "BAD_DATA",
        "current_price": 100.5,
        "setup_label": "No Trade",
        "trade_bias": "watch",
    }
    with patch("src.data.datafill.enrichment_bridge._load_price_cache", return_value=None), patch(
        "src.data.datafill.enrichment_bridge._load_fundamentals_cache",
        return_value=None,
    ), patch(
        "src.data.datafill.enrichment_bridge._load_catalyst_cache",
        return_value=None,
    ), patch(
        "src.data_fetchers.ohlcv_cache.fetch_with_cache",
        return_value=(df, {"source": "cache", "cache_hit": True}),
    ):
        out = enrich_record_from_datafill(record)
    assert out.get("data_status") in ("OK", "WARNING")


def test_bad_data_stays_blocked():
    record = {"ticker": "X", "data_status": "BAD_DATA"}
    tier = classify_candidate_tier(record, top5_tickers=set())
    assert tier["tier"] == "Blocked Candidate"


def test_avoid_with_diagnostic_risk_plan_is_watchlist():
    record = {
        "ticker": "PLTR",
        "data_status": "OK",
        "research_board_summary": {"research_classification": "Avoid / Poor Evidence"},
        "analyst_reports": {
            "backtest": {"backtest_edge_label": "INSUFFICIENT"},
            "research_board": {"research_classification": "Avoid / Poor Evidence"},
        },
        "risk_plan": {
            "target_price": 126.0,
            "invalidation_price": 118.0,
            "estimated_rr": 0.14,
            "risk_plan_type": "diagnostic_only",
            "risk_label": "WEAK_RISK",
        },
    }
    tier = classify_candidate_tier(record, top5_tickers=set())
    assert tier["tier"] == "Watchlist Candidate"
    assert tier["researchable"] is True
    assert "classification avoid" in " ".join(tier.get("watchlist_blockers") or [])


def test_actionable_blocker_has_command():
    info = explain_blocker("missing_target")
    assert "build-risk-plans" in (info.get("next_command") or "")


def test_manual_review_actionable_status():
    item = build_manual_review_item(
        {"ticker": "PLTR", "data_status": "BAD_DATA", "manual_review_required": True}
    )
    assert item["status"] == "needs_data_refresh"
    assert item["next_command"]
    assert item["status"] != "Failed"


def test_readiness_labels():
    assert _score_label(60) == "Research Usable"
    assert _score_label(40) == "Diagnostic Only"


def test_board_payload_includes_readiness_fields():
    with patch("src.app.research_dashboard.load_latest_research_records", return_value=([], "none", None)), patch(
        "src.app.research_dashboard._load_journal_panel", return_value={"entries": []}
    ), patch("src.app.research_dashboard._load_ai_evaluation_board", return_value={"evaluations": []}), patch(
        "src.app.research_dashboard._load_pro_dashboard_links", return_value={}
    ), patch("src.app.research_dashboard._load_system_status_brief", return_value={"available": False}):
        from src.app.research_dashboard import build_research_board_payload

        payload = build_research_board_payload()
    assert "market_context" in payload
    assert "actionable_blockers" in payload
    assert "candidate_partitions" in payload
    assert "readiness" in payload
