"""
Macro / regime data source tracking — VIX, indices, FRED awareness.
Backtests must use observation dates to avoid lookahead.
"""

from __future__ import annotations

from typing import Any, Dict, List


def build_macro_source_context(record: Dict[str, Any]) -> Dict[str, Any]:
    missing: List[str] = []
    vix_src = "yahoo" if record.get("vix") is not None else None
    if not vix_src:
        missing.append("vix")

    spy_src = "yahoo" if record.get("spy_trend") or record.get("market_regime") else None
    qqq_src = "yahoo" if record.get("qqq_trend") else None

    if not record.get("rates_context"):
        missing.append("fred_rates")
    if not record.get("inflation_context"):
        missing.append("fred_inflation")

    regime = record.get("market_regime") or record.get("macro_regime_label") or "unknown"

    available = sum(1 for s in (vix_src, spy_src, qqq_src) if s)
    conf = "Medium" if available >= 2 else "Low" if available == 1 else "Insufficient"

    return {
        "vix_source": vix_src,
        "spy_trend_source": spy_src,
        "qqq_trend_source": qqq_src,
        "rates_source": record.get("rates_source"),
        "inflation_source": record.get("inflation_source"),
        "employment_source": record.get("employment_source"),
        "macro_source_confidence": conf,
        "macro_missing_inputs": missing,
        "macro_regime_label": regime,
        "backtest_no_lookahead_required": True,
        "fred_vintage_warning": "FRED revised series require vintage dates for backtests",
    }
