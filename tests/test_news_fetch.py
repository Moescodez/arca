"""News multi-source fetch regression tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_fetch_news_multi_source_yahoo_fallback():
    from src.data.multi_source_fetcher import fetch_news_multi_source

    fake_news = [
        {
            "content": {
                "title": "Palantir beats expectations",
                "pubDate": "2026-06-20T12:00:00Z",
                "provider": {"displayName": "Reuters"},
                "canonicalUrl": {"url": "https://finance.yahoo.com/test"},
            }
        }
    ]
    mock_ticker = MagicMock()
    mock_ticker.news = fake_news

    with patch("src.data_fetchers.news_fetcher.NewsDataFetcher.fetch_headlines", return_value=[]):
        with patch("src.data_fetchers.finnhub_fetcher.FinnhubDataFetcher.get_company_news", return_value=[]):
            with patch("yfinance.Ticker", return_value=mock_ticker):
                payload = fetch_news_multi_source("PLTR", refresh=True)

    assert payload["status"] == "Single Source"
    assert len(payload["items"]) == 1
    assert payload["items"][0]["headline"] == "Palantir beats expectations"


def test_analyst_inspection_news_present_with_items():
    from src.research.analyst_inspection import _score_desk

    with patch(
        "src.research.analyst_inspection.load_artifact",
        return_value={"items": [{"headline": "a"}, {"headline": "b"}, {"headline": "c"}]},
    ):
        status, note = _score_desk("news", {"ticker": "PLTR"})
    assert status == "present"
    assert note == "3 items"
