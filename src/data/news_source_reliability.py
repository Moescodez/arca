"""
News and catalyst source reliability tracking.
"""

from __future__ import annotations

from typing import Any, Dict, List


def analyze_news_sources(record: Dict[str, Any]) -> Dict[str, Any]:
    sentiment = record.get("sentiment") or {}
    status = str(sentiment.get("status") or "")
    skipped = status == "skipped" or record.get("news_skipped") is True

    attempted: List[str] = []
    available: List[str] = []
    warnings: List[str] = []

    if skipped:
        return {
            "news_skipped": True,
            "news_sources_attempted": [],
            "news_sources_available": [],
            "confidence_label": "Insufficient",
            "catalyst_confidence_label": "Low",
            "warnings": ["news intentionally skipped (--no-news or --fast)"],
            "timeout_count": 0,
        }

    for src in ("finnhub", "newsapi"):
        attempted.append(src)
        if sentiment.get(f"{src}_available") or sentiment.get("source") == src:
            available.append(src)

    if sentiment.get("available") or sentiment.get("headline_count", 0) > 0:
        if sentiment.get("source"):
            available.append(str(sentiment["source"]))

    headlines = int(sentiment.get("headline_count") or sentiment.get("article_count") or 0)
    timeouts = int(sentiment.get("timeout_count") or 0)

    if not available:
        warnings.append("no news sources returned data — catalyst context may be incomplete")
        conf = "Insufficient"
    elif len(available) == 1:
        warnings.append("single news source — insufficient source coverage")
        conf = "Low"
    else:
        conf = "Medium"

    if timeouts:
        warnings.append(f"news API timeouts: {timeouts}")

    catalyst_conf = "Medium" if record.get("quartr_summary_available") else conf

    return {
        "news_skipped": False,
        "news_sources_attempted": attempted,
        "news_sources_available": available,
        "headlines_count": headlines,
        "latest_news_time": sentiment.get("latest_time"),
        "duplicate_headlines_removed": sentiment.get("deduped", False),
        "confidence_label": conf,
        "catalyst_confidence_label": catalyst_conf,
        "timeout_count": timeouts,
        "warnings": warnings,
        "manual_catalyst_notes_available": bool(record.get("quartr_summary_available")),
    }
