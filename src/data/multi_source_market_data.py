"""
Multi-source market data — OHLCV and quotes with provenance and agreement checks.
Never fabricates bars. Research-only.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.data.data_contracts import OHLCVFrameMeta, QuoteRecord
from src.data_fetchers.ohlcv_cache import fetch_with_cache, is_stale, read_cache

QUOTE_TOLERANCE_PCT = 1.5
QUOTE_CONFLICT_PCT = 3.0


def _period_to_days(period: str) -> int:
    p = period.lower().strip()
    if p.endswith("mo"):
        return int(p.replace("mo", "")) * 22
    if p.endswith("y"):
        return int(p.replace("y", "")) * 252
    if p.endswith("d"):
        return int(p.replace("d", ""))
    return 90


def _fetch_polygon_ohlcv(ticker: str, period: str, interval: str) -> Tuple[pd.DataFrame, Optional[str]]:
    if interval != "1d":
        return pd.DataFrame(), None
    try:
        from src.data_fetchers.polygon_fetcher import PolygonDataFetcher

        for key_env, base, name in (
            ("MASSIVE_API_KEY", "https://api.massive.com", "massive"),
            ("POLYGON_API_KEY", "https://api.polygon.io", "polygon"),
        ):
            api_key = os.getenv(key_env, "").strip()
            if not api_key:
                continue
            pf = PolygonDataFetcher(api_key=api_key, base_url=base, source_name=name)
            if pf.is_disabled:
                continue
            days = _period_to_days(period)
            df = pf.get_daily_bars(ticker, days=min(days, 500))
            if df is not None and not df.empty:
                return df, name
    except Exception:
        pass
    return pd.DataFrame(), None


def fetch_ohlcv_multi(
    ticker: str,
    period: str = "3mo",
    interval: str = "1d",
    *,
    prefer_cache: bool = True,
) -> Tuple[pd.DataFrame, OHLCVFrameMeta]:
    """Try cache → polygon → yahoo. Record all attempts."""
    symbol = ticker.upper().strip()
    attempts: List[str] = []
    meta = OHLCVFrameMeta(ticker=symbol, interval=interval, source_attempts=attempts)

    if prefer_cache:
        attempts.append("local_cache")
        df, cache_meta = read_cache(symbol, period, interval)
        if df is not None and not df.empty:
            meta.source = "local_ohlcv_cache"
            meta.cache_used = True
            meta.rows = len(df)
            meta.start = str(df.index[0])[:10]
            meta.end = str(df.index[-1])[:10]
            meta.stale_cache_warning = is_stale(cache_meta)
            meta.confidence = "Medium" if meta.stale_cache_warning else "High"
            meta.source_attempts = attempts
            if cache_meta:
                meta.cache_age_days = None
            return df, meta

    attempts.append("polygon_massive")
    df, poly_src = _fetch_polygon_ohlcv(symbol, period, interval)
    if df is not None and not df.empty:
        meta.source = poly_src or "polygon"
        meta.rows = len(df)
        meta.start = str(df.index[0])[:10]
        meta.end = str(df.index[-1])[:10]
        meta.confidence = "High"
        meta.source_attempts = attempts
        return df, meta

    attempts.append("yahoo")
    df, info = fetch_with_cache(symbol, period, interval, prefer_cache=False)
    meta.source_attempts = attempts
    if df is not None and not df.empty:
        meta.source = info.get("source") or "yahoo"
        meta.rows = len(df)
        meta.start = str(df.index[0])[:10]
        meta.end = str(df.index[-1])[:10]
        meta.cache_used = bool(info.get("cache_hit"))
        meta.stale_cache_warning = bool(info.get("cache_stale"))
        meta.confidence = "Medium" if meta.source == "yahoo" else "High"
        return df, meta

    meta.source = "empty"
    meta.missing_bars = True
    meta.confidence = "Insufficient"
    return pd.DataFrame(), meta


def fetch_quotes_multi(ticker: str) -> List[QuoteRecord]:
    """Collect quotes from available sources without fabricating prices."""
    symbol = ticker.upper().strip()
    quotes: List[QuoteRecord] = []

    try:
        from src.data.market_data_service import MarketDataService

        svc = MarketDataService()
        for fetcher in svc._quote_fetchers:
            if getattr(fetcher, "is_disabled", False):
                continue
            try:
                q = fetcher.get_realtime_quote(symbol)
                price = float(q.get("last") or 0)
                if price > 0:
                    quotes.append(
                        QuoteRecord(
                            ticker=symbol,
                            price=price,
                            source=str(q.get("source") or "polygon"),
                            confidence="Medium",
                        )
                    )
            except Exception:
                continue
        yq = svc._yahoo.get_live_quote(symbol)
        yp = yq.get("price")
        if yp and float(yp) > 0:
            quotes.append(
                QuoteRecord(
                    ticker=symbol,
                    price=float(yp),
                    source=str(yq.get("source") or "yahoo"),
                    confidence="Medium",
                )
            )
    except Exception:
        pass

    return quotes


def compare_quote_sources(quotes: List[QuoteRecord]) -> Dict[str, Any]:
    prices = [q.price for q in quotes if q.price and q.price > 0]
    if not prices:
        return {"agreement_status": "Missing", "confidence": "Insufficient", "source_count": 0}
    if len(prices) == 1:
        return {
            "agreement_status": "Single Source",
            "confidence": "Low",
            "source_count": 1,
            "warnings": ["insufficient source coverage — manual verification required"],
        }
    lo, hi = min(prices), max(prices)
    spread_pct = (hi - lo) / lo * 100 if lo else 0
    if spread_pct >= QUOTE_CONFLICT_PCT:
        return {
            "agreement_status": "Conflict",
            "confidence": "Low",
            "source_count": len(prices),
            "spread_pct": round(spread_pct, 3),
            "warnings": [f"quote sources differ by {spread_pct:.2f}% — manual verification required"],
        }
    if spread_pct >= QUOTE_TOLERANCE_PCT:
        return {
            "agreement_status": "Mixed",
            "confidence": "Medium",
            "source_count": len(prices),
            "spread_pct": round(spread_pct, 3),
        }
    return {
        "agreement_status": "Strong",
        "confidence": "High",
        "source_count": len(prices),
        "spread_pct": round(spread_pct, 3),
    }


def build_market_data_summary(
    ticker: str,
    ohlcv_meta: OHLCVFrameMeta,
    quote_comparison: Dict[str, Any],
) -> Dict[str, Any]:
    warnings = list(quote_comparison.get("warnings") or [])
    if ohlcv_meta.stale_cache_warning:
        warnings.append("stale data warning — cache older than threshold")
    if ohlcv_meta.missing_bars:
        warnings.append("OHLCV missing — scan/backtest may skip ticker")

    score_map = {"High": 85, "Medium": 60, "Low": 35, "Insufficient": 10}
    ohlcv_score = score_map.get(ohlcv_meta.confidence, 20)
    quote_score = score_map.get(quote_comparison.get("confidence", "Insufficient"), 20)
    combined = round((ohlcv_score + quote_score) / 2, 1)

    label = "High" if combined >= 75 else "Medium" if combined >= 50 else "Low" if combined >= 25 else "Insufficient"

    return {
        "data_source_summary": f"OHLCV {ohlcv_meta.source} | Quote {quote_comparison.get('agreement_status', 'Missing')}",
        "price_source": quote_comparison.get("primary_source", ohlcv_meta.source),
        "ohlcv_source": ohlcv_meta.source,
        "quote_source": quote_comparison.get("primary_source"),
        "source_attempts": ohlcv_meta.source_attempts,
        "source_agreement_status": quote_comparison.get("agreement_status", "Missing"),
        "source_confidence_score": combined,
        "source_confidence_label": label,
        "source_warnings": warnings,
        "cache_used": ohlcv_meta.cache_used,
        "cache_age_days": ohlcv_meta.cache_age_days,
        "manual_verification_needed": label in ("Low", "Insufficient")
            or quote_comparison.get("agreement_status") in ("Conflict", "Single Source", "Missing"),
    }


def enrich_snapshot_provenance(snap: Any) -> Dict[str, Any]:
    """Attach multi-source provenance to a MarketDataSnapshot after base fetch."""
    ohlcv_meta = OHLCVFrameMeta(
        ticker=snap.ticker,
        source=snap.ohlcv_source or "yahoo",
        rows=len(snap.ohlcv) if snap.ohlcv is not None else 0,
        start=str(snap.ohlcv.index[0])[:10] if not snap.ohlcv.empty else None,
        end=str(snap.ohlcv.index[-1])[:10] if not snap.ohlcv.empty else None,
        confidence="Medium" if snap.ohlcv_source == "yahoo" else "High",
        source_attempts=[snap.ohlcv_source_attempted or "yahoo"],
        missing_bars=snap.ohlcv.empty,
    )
    quotes = fetch_quotes_multi(snap.ticker)
    cmp = compare_quote_sources(quotes)
    if quotes:
        cmp["primary_source"] = quotes[0].source
    elif snap.live_quote_source:
        cmp["primary_source"] = snap.live_quote_source
        cmp["agreement_status"] = "Single Source"
    summary = build_market_data_summary(snap.ticker, ohlcv_meta, cmp)
    for w in summary.get("source_warnings") or []:
        if w not in snap.warnings:
            snap.warnings.append(w)
    return summary
