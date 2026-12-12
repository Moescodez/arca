"""
Phase D — Setup-style categories for broad scanner grouping.

Maps scan records into Bullish / Bearish Continuation tabs (not reversals).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.opportunity_universes import (
    CATEGORY_BEARISH_CONTINUATION,
    CATEGORY_BULLISH_CONTINUATION,
)


def classify_setup_style_category(record: Dict[str, Any]) -> Optional[str]:
    """Return continuation category key or None when style is unclear/reversal."""
    meta = record.get("rules_metadata") or {}
    if meta.get("reversal_setup") or record.get("reversal_setup"):
        return None
    if meta.get("counter_trend") or record.get("counter_trend"):
        return None

    bias = str(record.get("trade_bias") or "").lower()
    trend = str(record.get("primary_trend") or "").lower()
    grade = record.get("setup_label")

    if grade == "No Trade" and bias not in ("long", "short"):
        return None

    if bias == "long" and trend == "bullish":
        return CATEGORY_BULLISH_CONTINUATION
    if bias == "short" and trend == "bearish":
        return CATEGORY_BEARISH_CONTINUATION
    return None


def enrich_setup_style(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach setup_style_category and merge into categories list."""
    style = classify_setup_style_category(record)
    if not style:
        return {"setup_style_category": None}

    cats: List[str] = list(record.get("categories") or [])
    if style not in cats:
        cats.append(style)
    return {
        "setup_style_category": style,
        "categories": sorted(set(cats)),
    }
