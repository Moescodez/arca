"""
Document source awareness — SEC filings metadata + TV-MIRROR1 + optional manual notes.
No TradingView page scraping.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
QUARTR_NOTES_DIR = ROOT / "logs" / "research" / "quartr_notes"
TV_CACHE = ROOT / "data" / "cache" / "tv_equivalent"


def _quartr_notes_available(ticker: str) -> bool:
    try:
        from src.strategy.quartr_research import get_latest_quartr_note

        return bool(get_latest_quartr_note(ticker.upper()))
    except Exception:
        if not QUARTR_NOTES_DIR.exists():
            return False
        for p in QUARTR_NOTES_DIR.glob("*.json"):
            if ticker.upper() in p.name.upper():
                return True
        return False


def _tv_equivalent_available(ticker: str) -> bool:
    sym = ticker.upper()
    if not TV_CACHE.exists():
        return False
    return any(TV_CACHE.glob(f"{sym}_*.json"))


def fetch_sec_filing_hints(ticker: str) -> Dict[str, Any]:
    """SEC EDGAR filing dates via data.sec.gov (no fabricated dates)."""
    from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_hints as _fetch

    return _fetch(ticker)


def build_document_status(tickers: List[str]) -> Dict[str, Any]:
    results: Dict[str, Any] = {}
    for ticker in tickers:
        sym = ticker.upper().strip()
        quartr = _quartr_notes_available(sym)
        tv_mirror = _tv_equivalent_available(sym)
        sec = fetch_sec_filing_hints(sym)
        missing = []
        if not quartr and not tv_mirror:
            missing.append("tv_mirror_or_quartr_notes")
        if not sec.get("available"):
            missing.append("sec_edgar_filings")

        sec_ok = bool(sec.get("available"))
        if quartr and sec_ok:
            conf = "High"
        elif tv_mirror and sec_ok:
            conf = "High"
        elif tv_mirror or quartr:
            conf = "Medium"
        elif sec_ok:
            conf = "Medium"
        else:
            conf = "Insufficient"

        results[sym] = {
            "ticker": sym,
            "manual_quartr_notes_available": quartr,
            "tradingview_equivalent_connected": tv_mirror,
            "manual_tradingview_documents_checked": tv_mirror,
            "sec_filings": sec,
            "latest_10k_date": sec.get("latest_10k_date"),
            "latest_10q_date": sec.get("latest_10q_date"),
            "latest_8k_date": sec.get("latest_8k_date"),
            "documents_checked": quartr or tv_mirror,
            "document_source_confidence": conf,
            "missing_document_inputs": missing,
            "suggested_manual_checks": [
                "Run: python main.py refresh-tv-equivalent-data --tickers "
                f"{sym} --safe (replaces Quartr when unavailable)",
                "SEC EDGAR wired — 8-K catalyst fallback when Quartr absent",
                "Optional: import Quartr CSV or TradingView replay journal for transcript-level detail",
            ],
        }
    return {
        "tickers": results,
        "disclaimer": "TV-MIRROR1 uses official APIs only — no TradingView page scraping.",
    }
