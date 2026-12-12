"""CLI: data-status command."""

from __future__ import annotations

import json

from src.data_fetchers.ohlcv_cache import CACHE_DIR, list_cache_status


def build_data_status() -> dict:
    from src.data.data_source_registry import _api_key_status

    cache = list_cache_status()
    cached = {e["ticker"]: e for e in cache.get("entries") or []}
    sources = []
    if cached:
        sources.append("local_ohlcv_cache")
    keys = _api_key_status()
    if keys.get("POLYGON_API_KEY") == "SET" or keys.get("MASSIVE_API_KEY") == "SET":
        sources.append("polygon_massive")
    sources.append("yahoo")
    return {
        "cache_dir": str(CACHE_DIR),
        "cached_tickers": list(cached.keys()),
        "entries": cache.get("entries") or [],
        "missing_tickers": [],
        "stale_cache_warning": cache.get("stale_warning"),
        "cache_quality_summary": cache.get("cache_quality_summary"),
        "latest_successful_source": "cache" if cached else "yahoo",
        "api_key_status": keys,
        "multi_source_enabled": True,
    }


def format_data_status_console(status: dict) -> str:
    lines = [
        "",
        "DATA STATUS",
        "=" * 40,
        f"Cache dir: {status.get('cache_dir')}",
        f"Cached: {len(status.get('cached_tickers') or [])} tickers",
    ]
    for e in status.get("entries") or []:
        stale = " (stale)" if e.get("stale") else ""
        lines.append(f"  · {e.get('ticker')}: {e.get('start')} → {e.get('end')} n={e.get('rows')}{stale}")
    if status.get("stale_cache_warning"):
        lines.append("  ⚠️  Stale cache warning — refresh with cache-ohlcv")
    return "\n".join(lines)
