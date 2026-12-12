"""
Point-in-time fundamentals awareness — avoid lookahead in historical validation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional


def fundamentals_available_as_of(
    entry_date: str,
    *,
    pit_records: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Determine if fundamentals were knowable on entry_date.
    Without stored filing timeline, marks current-data only / not PIT safe.
    """
    records = pit_records or []
    known: List[Dict] = []
    for rec in records:
        known_date = rec.get("known_as_of_date") or rec.get("filing_date")
        if known_date and str(known_date)[:10] <= str(entry_date)[:10]:
            known.append(rec)

    if known:
        latest = max(known, key=lambda r: str(r.get("known_as_of_date", "")))
        return {
            "fundamentals_pit_safe": True,
            "fundamentals_known_as_of": latest.get("known_as_of_date"),
            "fundamentals_lookahead_warning": False,
            "filings_source_confidence": "medium",
            "source": latest.get("source", "sec_edgar"),
            "fiscal_period": latest.get("fiscal_period"),
        }

    return {
        "fundamentals_pit_safe": False,
        "fundamentals_known_as_of": None,
        "fundamentals_lookahead_warning": True,
        "filings_source_confidence": "low",
        "warning": "current-data only / not PIT safe — fundamentals may include future information",
        "source": "yahoo_current_snapshot",
    }


def build_pit_status(tickers: List[str]) -> Dict[str, Any]:
    results = {}
    for t in tickers:
        sym = t.upper().strip()
        pit = fundamentals_available_as_of(datetime.now().strftime("%Y-%m-%d"))
        pit["ticker"] = sym
        pit["pit_data_available"] = False
        pit["recommendation"] = "Use validation backtest with fundamentals_lookahead_warning acknowledged"
        results[sym] = pit
    return {
        "tickers": results,
        "disclaimer": "Full SEC filing timeline cache not required for scans — required for PIT-safe fundamentals backtests.",
    }


def format_pit_console(payload: Dict[str, Any]) -> str:
    lines = ["", "POINT-IN-TIME FUNDAMENTALS STATUS", "=" * 50]
    for sym, info in (payload.get("tickers") or {}).items():
        safe = info.get("fundamentals_pit_safe")
        lines.append(f"  · {sym}: PIT safe={safe} | {info.get('warning', 'see report')}")
    return "\n".join(lines)
