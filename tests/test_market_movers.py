"""Tests for ThesisIQ market movers (mocked quotes, payload shape, guardrails)."""

from __future__ import annotations

import re
from unittest.mock import MagicMock, patch

import pandas as pd

from src.research.ai_guardrails import FORBIDDEN_PATTERNS
from src.research.market_movers import (
    build_market_context_summary,
    clear_market_movers_cache,
    fetch_market_movers,
)


def _bars(closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Open": closes,
            "High": [c * 1.01 for c in closes],
            "Low": [c * 0.99 for c in closes],
            "Close": closes,
            "Volume": [1_000_000] * len(closes),
        }
    )


def _mock_fetcher(rows: dict[str, list[float]]) -> MagicMock:
    fetcher = MagicMock()

    def _meta(sym: str, period: str = "5d", interval: str = "1d"):
        from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta

        closes = rows.get(sym.upper(), [])
        meta = OhlcvFetchMeta(ticker=sym, period=period, interval=interval)
        if closes:
            meta.dataframe = _bars(closes)
            meta.source = "yahoo_download"
        else:
            meta.dataframe = pd.DataFrame()
            meta.source = "empty"
        return meta

    fetcher.get_data_with_meta.side_effect = _meta
    fetcher.get_live_quote.return_value = {"price": None, "source": None}
    return fetcher


def test_fetch_market_movers_payload_shape():
    clear_market_movers_cache()
    rows = {
        "SPY": [580.0, 582.5],
        "QQQ": [500.0, 503.0],
        "IWM": [220.0, 221.0],
        "DIA": [420.0, 421.0],
        "BTC-USD": [95000.0, 96000.0],
        "^VIX": [18.0, 17.5],
        "SMH": [250.0, 253.0],
        "GLD": [230.0, 231.0],
    }
    with patch("src.research.market_movers.time.sleep"), patch(
        "src.data_fetchers.yahoo_fetcher.YahooDataFetcher", return_value=_mock_fetcher(rows)
    ):
        payload = fetch_market_movers(force_refresh=True)

    assert payload["source"] == "yahoo_finance"
    assert payload["freshness"] in ("live", "partial")
    assert len(payload["movers"]) == 8
    spy = next(m for m in payload["movers"] if m["symbol"] == "SPY")
    assert spy["name"] == "S&P 500"
    assert spy["price"] == 582.5
    assert spy["change_pct"] == round((582.5 / 580.0 - 1) * 100, 2)
    assert spy["day_range"] is not None
    assert spy["freshness"] == "ok"
    assert "context" in payload
    assert payload["summary"]


def test_missing_quote_not_fabricated():
    clear_market_movers_cache()
    with patch("src.research.market_movers.time.sleep"), patch(
        "src.data_fetchers.yahoo_fetcher.YahooDataFetcher", return_value=_mock_fetcher({})
    ):
        payload = fetch_market_movers(force_refresh=True)

    assert payload["freshness"] == "missing"
    for mover in payload["movers"]:
        assert mover["price"] is None
        assert mover["freshness"] == "missing"


def test_build_market_context_summary_no_forbidden_language():
    movers = [
        {"symbol": "SPY", "change_pct": 0.6, "price": 580.0},
        {"symbol": "QQQ", "change_pct": 0.8, "price": 500.0},
        {"symbol": "SMH", "change_pct": 1.2, "price": 250.0},
        {"symbol": "^VIX", "price": 16.0},
        {"symbol": "BTC-USD", "change_pct": 2.5, "price": 96000.0},
    ]
    ctx = build_market_context_summary(movers)
    summary = ctx["summary"]
    assert ctx["research_only"] is True
    assert ctx["risk_tone"] in ("risk_on", "risk_off", "mixed")
    for pat in FORBIDDEN_PATTERNS:
        assert not pat.search(summary), f"Forbidden pattern in summary: {pat.pattern}"
    assert not re.search(r"\bbuy\b|\bsell\b", summary, re.I)


def test_risk_off_summary_when_indices_weak():
    movers = [
        {"symbol": "SPY", "change_pct": -0.8},
        {"symbol": "QQQ", "change_pct": -1.0},
        {"symbol": "SMH", "change_pct": -1.5},
        {"symbol": "BTC-USD", "change_pct": -2.0},
    ]
    ctx = build_market_context_summary(movers)
    assert ctx["risk_tone"] == "risk_off"
    assert "risk-off" in ctx["summary"].lower() or "pressure" in ctx["summary"].lower()


def test_cache_reused_without_force_refresh():
    clear_market_movers_cache()
    rows = {"SPY": [100.0, 101.0], "QQQ": [100.0, 101.0], "IWM": [100.0, 101.0],
            "DIA": [100.0, 101.0], "BTC-USD": [100.0, 101.0], "^VIX": [20.0, 19.0],
            "SMH": [100.0, 101.0], "GLD": [100.0, 101.0]}
    mock_cls = patch("src.data_fetchers.yahoo_fetcher.YahooDataFetcher", return_value=_mock_fetcher(rows))
    with patch("src.research.market_movers.time.sleep"), mock_cls as cls:
        first = fetch_market_movers(force_refresh=True)
        second = fetch_market_movers(force_refresh=False)
    assert first["generated_at"] == second["generated_at"]
    assert cls.call_count == 1
