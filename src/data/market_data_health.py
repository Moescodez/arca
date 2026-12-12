"""
Phase F1 — Market data source health probes for system-check and diagnostics.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Literal, Optional

import pandas as pd

from src.utils.log_sanitize import mask_secrets

StatusLevel = Literal["PASS", "WARNING", "FAIL", "SKIPPED"]


def probe_market_data_health(*, live_probe: bool = True) -> Dict[str, Any]:
    """
    Probe Yahoo OHLCV/quote and Polygon/Massive config without faking data.

    Returns polygon_status, yahoo_quote_status, yahoo_ohlcv_status,
    fallback_status, latest_successful_source, and detail lines.
    """
    if not live_probe:
        return _health_payload(
            polygon_status=_probe_polygon_config(),
            yahoo_ohlcv_status="SKIPPED",
            yahoo_quote_status="SKIPPED",
            fallback_status="live_probe_disabled",
            latest_successful_source="none",
            details=["Live market data probe skipped"],
        )

    from src.data.market_data_service import MarketDataService
    from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

    yahoo = YahooDataFetcher(cache_ttl=1)
    polygon_status = _probe_polygon_config()
    yahoo_ohlcv_status: StatusLevel = "SKIPPED"
    yahoo_quote_status: StatusLevel = "SKIPPED"
    fallback_status = "not_probed"
    latest_successful_source = "none"
    details: list[str] = []

    probe_ticker = "SPY"
    period = "5d"
    interval = "1d"

    meta = yahoo.get_data_with_meta(probe_ticker, period, interval)
    if not meta.dataframe.empty:
        yahoo_ohlcv_status = "PASS"
        latest_successful_source = meta.source
        details.append(
            f"Yahoo OHLCV OK for {probe_ticker} via {meta.source} "
            f"(period={meta.period}, interval={meta.interval}, rows={len(meta.dataframe)})"
        )
    else:
        yahoo_ohlcv_status = "WARNING"
        details.append(meta.failure_message(probe_ticker))

    quote = yahoo.get_live_quote(probe_ticker)
    q_price = quote.get("price")
    q_source = quote.get("source")
    if q_price and float(q_price) > 0 and q_source:
        yahoo_quote_status = "PASS"
        if latest_successful_source == "none":
            latest_successful_source = str(q_source)
        details.append(f"Yahoo quote OK for {probe_ticker}: {q_source}")
    else:
        yahoo_quote_status = "WARNING" if yahoo_ohlcv_status == "PASS" else "WARNING"
        details.append(
            f"{probe_ticker}: quote unavailable (OHLCV={'yes' if not meta.dataframe.empty else 'no'})"
        )

    svc = MarketDataService(cache_ttl=1)
    snap = svc.fetch(probe_ticker, period=period, interval=interval, prefer_live=True)
    if not snap.ohlcv.empty:
        latest_successful_source = snap.ohlcv_source or latest_successful_source
        if snap.live_quote_source:
            details.append(
                f"Unified fetch: OHLCV={snap.ohlcv_source}, quote={snap.live_quote_source}"
            )
        fallback_status = "yahoo_primary"
        if polygon_status in ("PASS", "WARNING") and snap.live_quote_source:
            if str(snap.live_quote_source).startswith(("polygon", "massive")):
                fallback_status = "polygon_quote_yahoo_ohlcv"
                latest_successful_source = snap.live_quote_source
    elif snap.ohlcv_failure_reason:
        fallback_status = "yahoo_failed"
        details.append(snap.ohlcv_failure_reason)
    else:
        fallback_status = "all_sources_failed"

    if polygon_status == "SKIPPED":
        fallback_status = (
            "yahoo_only_no_polygon_key"
            if yahoo_ohlcv_status == "PASS"
            else fallback_status
        )
    elif polygon_status == "FAIL":
        fallback_status = "polygon_disabled_yahoo_fallback"

    return _health_payload(
        polygon_status=polygon_status,
        yahoo_ohlcv_status=yahoo_ohlcv_status,
        yahoo_quote_status=yahoo_quote_status,
        fallback_status=fallback_status,
        latest_successful_source=latest_successful_source,
        details=details,
        polygon_detail=_polygon_detail(),
    )


def _probe_polygon_config() -> StatusLevel:
    from src.data_fetchers.polygon_fetcher import PolygonDataFetcher

    key = (os.getenv("POLYGON_API_KEY") or "").strip()
    massive = (os.getenv("MASSIVE_API_KEY") or "").strip()
    if not key and not massive:
        return "SKIPPED"
    any_ok = False
    if key:
        fetcher = PolygonDataFetcher(api_key=key, source_name="polygon")
        if not fetcher.is_disabled:
            any_ok = True
    if massive:
        fetcher = PolygonDataFetcher(
            api_key=massive,
            base_url="https://api.massive.com",
            source_name="massive",
        )
        if not fetcher.is_disabled:
            any_ok = True
    if any_ok:
        return "PASS"
    return "FAIL"


def _polygon_detail() -> str:
    from src.data_fetchers.polygon_fetcher import PolygonDataFetcher  # noqa: F401

    parts = []
    for label, key, base, name in (
        ("polygon", os.getenv("POLYGON_API_KEY", ""), "https://api.polygon.io", "polygon"),
        ("massive", os.getenv("MASSIVE_API_KEY", ""), "https://api.massive.com", "massive"),
    ):
        k = (key or "").strip()
        if not k:
            continue
        f = PolygonDataFetcher(api_key=k, base_url=base, source_name=name)
        if f.is_disabled:
            parts.append(f"{label}: disabled ({f.disable_reason})")
        else:
            parts.append(f"{label}: configured")
    return "; ".join(parts) if parts else "no_polygon_keys"


def _health_payload(
    *,
    polygon_status: StatusLevel,
    yahoo_ohlcv_status: StatusLevel,
    yahoo_quote_status: StatusLevel,
    fallback_status: str,
    latest_successful_source: str,
    details: list[str],
    polygon_detail: str = "",
) -> Dict[str, Any]:
    overall = "PASS"
    if yahoo_ohlcv_status == "WARNING" or yahoo_quote_status == "WARNING":
        overall = "WARNING"
    if yahoo_ohlcv_status == "FAIL" or polygon_status == "FAIL":
        overall = "WARNING"
    return {
        "polygon_status": polygon_status,
        "yahoo_quote_status": yahoo_quote_status,
        "yahoo_ohlcv_status": yahoo_ohlcv_status,
        "fallback_status": fallback_status,
        "latest_successful_source": latest_successful_source,
        "overall_market_data_status": overall,
        "polygon_detail": polygon_detail,
        "details": details,
    }


def format_data_failure_line(
    *,
    ticker: str,
    ohlcv_source_attempted: str,
    period: str,
    interval: str,
    reason: str,
    fallback_used: Optional[str] = None,
    quote_available: bool = False,
    quote_source: Optional[str] = None,
) -> str:
    """Single-line console explanation when OHLCV is missing."""
    quote_bit = (
        f"quote={quote_source or 'none'}"
        if quote_available
        else "quote=unavailable"
    )
    fb = f" | fallback={fallback_used}" if fallback_used else ""
    return (
        f"   ⚠️  {ticker}: OHLCV missing | source={ohlcv_source_attempted} | "
        f"period={period} | interval={interval} | {quote_bit} | reason={reason}{fb}"
    )


def detect_secret_leak_in_text(text: str) -> Optional[str]:
    masked = mask_secrets(text)
    if "apikey=" in text.lower() and "apikey=" in masked.lower():
        import re

        if re.search(r"apikey=[a-zA-Z0-9]{12,}", text, re.I) and "***REDACTED***" not in text:
            return "unmasked apiKey in output"
    if "token=" in text.lower():
        import re

        if re.search(r"token=[a-zA-Z0-9]{12,}", text, re.I) and "***REDACTED***" not in text:
            return "unmasked token in output"
    return None
