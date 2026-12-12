"""Attach full sentiment payload to scan records — Wave 2."""

from __future__ import annotations

from typing import Any, Dict, Optional


def enrich_record_sentiment(
    record: Dict[str, Any],
    sentiment: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Persist combined + per-source sentiment on journal/opportunity records."""
    if not sentiment:
        return {}

    finnhub = sentiment.get("finnhub") or {}
    newsapi = sentiment.get("newsapi") or {}
    news_block = sentiment.get("news") or finnhub or newsapi

    updates: Dict[str, Any] = {
        "sentiment_score": sentiment.get("combined"),
        "sentiment_signal": sentiment.get("signal"),
        "sentiment_strength": sentiment.get("strength"),
        "sentiment_data_status": sentiment.get("data_status", "missing"),
        "sentiment_notes": sentiment.get("notes"),
        "sentiment_sources": {
            "finnhub": {
                "score": finnhub.get("score"),
                "mentions": finnhub.get("mentions"),
                "source": finnhub.get("source"),
                "data_status": finnhub.get("data_status"),
            },
            "newsapi": {
                "score": newsapi.get("score"),
                "mentions": newsapi.get("mentions"),
                "source": newsapi.get("source"),
                "data_status": newsapi.get("data_status"),
            },
            "primary": news_block.get("source") if isinstance(news_block, dict) else None,
        },
        "news_mention_count": _total_mentions(finnhub, newsapi),
    }

    sources = dict(record.get("data_sources") or {})
    status = str(sentiment.get("data_status") or "missing")
    if status == "available":
        sources["news"] = "available"
    elif status == "mock":
        sources["news"] = "mock"
    elif status == "skipped":
        sources["news"] = "skipped"
    else:
        sources["news"] = sources.get("news") or "missing"
    updates["data_sources"] = sources

    integrations = dict(record.get("data_integrations") or {})
    integrations["news"] = sources["news"]
    integrations["sentiment"] = status
    updates["data_integrations"] = integrations

    return updates


def _total_mentions(*blocks) -> int:
    total = 0
    for block in blocks:
        if isinstance(block, dict):
            try:
                total += int(block.get("mentions") or 0)
            except (TypeError, ValueError):
                pass
    return total
