"""CLI: cache-ohlcv command."""

from __future__ import annotations

import sys
from typing import List, Optional

from src.data_fetchers.ohlcv_cache import fetch_with_cache, list_cache_status


def _parse_tickers(argv: List[str]) -> List[str]:
    for i, arg in enumerate(argv):
        if arg == "--tickers" and i + 1 < len(argv):
            rest = []
            for a in argv[i + 1 :]:
                if a.startswith("--"):
                    break
                rest.extend(a.split())
            return [t.upper() for t in rest if t.strip()]
    return ["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"]


def _parse_period(argv: List[str]) -> str:
    for i, arg in enumerate(argv):
        if arg == "--period" and i + 1 < len(argv):
            return argv[i + 1]
    return "2y"


def run_cache_ohlcv(argv: Optional[List[str]] = None) -> dict:
    argv = argv or sys.argv
    tickers = _parse_tickers(argv)
    period = _parse_period(argv)
    results = []
    for ticker in tickers:
        df, info = fetch_with_cache(ticker, period, prefer_cache=False)
        results.append(
            {
                "ticker": ticker,
                "rows": len(df) if df is not None else 0,
                "source": info.get("source"),
                "cached": info.get("cached", False),
                "reason": info.get("reason"),
            }
        )
    return {"period": period, "tickers": results, "cache_status": list_cache_status()}


def format_cache_console(payload: dict) -> str:
    lines = ["", "OHLCV CACHE", "=" * 40]
    for r in payload.get("tickers") or []:
        if r.get("rows"):
            lines.append(f"  ✅ {r['ticker']}: {r['rows']} bars ({r.get('source')})")
        else:
            lines.append(f"  ❌ {r['ticker']}: missing — {r.get('reason', 'no data')}")
    cs = payload.get("cache_status") or {}
    lines.append(f"\n  Cached tickers on disk: {cs.get('cached_tickers', 0)}")
    if cs.get("stale_warning"):
        lines.append("  ⚠️  Some cache entries are stale (>7 days) — consider refresh")
    return "\n".join(lines)
