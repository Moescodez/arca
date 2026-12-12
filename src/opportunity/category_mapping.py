"""Map tickers to sector, theme, category, and universe for Phase 16."""

from __future__ import annotations

from typing import Any, Dict, List

from configs.opportunity_universes import (
    CATEGORY_AVOID,
    CATEGORY_BACKTEST,
    CATEGORY_CUSTOM,
    CATEGORY_PLTR_DRIVERS,
    get_pltr_driver_themes_for_ticker,
    get_ticker_profile,
)
from src.opportunity.tiers import is_avoid_weak, is_trade_ready


def enrich_opportunity_metadata(
    record: Dict[str, Any],
    *,
    universe_key: str,
    universe_label: str,
    default_category: str,
) -> Dict[str, Any]:
    """Attach category, sector, theme, universe to a journal record."""
    ticker = str(record.get("ticker", "")).upper()
    profile = get_ticker_profile(ticker)

    sector = profile.get("sector", "Unknown")
    themes: List[str] = list(profile.get("themes") or [])
    category = profile.get("category") or default_category

    if universe_key == "pltr_drivers":
        themes = get_pltr_driver_themes_for_ticker(ticker)
        category = CATEGORY_PLTR_DRIVERS
    elif universe_key == "custom":
        category = profile.get("category") or CATEGORY_CUSTOM

    record["sector"] = sector
    record["theme"] = themes
    record["universe"] = universe_key
    record["universe_label"] = universe_label
    record["category"] = category
    record["categories"] = _all_categories(record, category)
    return record


def _all_categories(record: Dict[str, Any], primary: str) -> List[str]:
    cats = {primary}
    for theme in record.get("theme") or []:
        if theme in (
            "AI & Semiconductors",
            "Mega-Cap Tech",
            "ETFs & Leveraged ETFs",
            "High-Beta / Momentum",
            "Beaten-Down / Discount Zone",
        ):
            cats.add(theme)
    if is_trade_ready(record):
        from configs.opportunity_universes import CATEGORY_TRADE_READY

        cats.add(CATEGORY_TRADE_READY)
    if _is_avoid_weak(record):
        cats.add(CATEGORY_AVOID)
    if record.get("backtest_context_available"):
        cats.add(CATEGORY_BACKTEST)
    return sorted(cats)


def _is_avoid_weak(record: Dict[str, Any]) -> bool:
    return is_avoid_weak(record)
