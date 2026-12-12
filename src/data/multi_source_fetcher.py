"""
DATAEDGE1 — Multi-source fetch manager (wraps existing clients).
Check/report by default; refresh only when explicitly requested.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.corroborated_data import build_corroborated_point
from src.data.source_agreement import (
    build_source_agreement_report,
    score_fundamentals_agreement,
    score_price_agreement,
)

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "cache" / "multi_source"


def _cache_path(ticker: str, field_group: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{ticker.upper()}_{field_group}.json"


def _write_cache_meta(ticker: str, field_group: str, payload: Dict[str, Any]) -> str:
    path = _cache_path(ticker, field_group)
    payload.setdefault("fetched_at", datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


def _read_cache(ticker: str, field_group: str) -> Optional[Dict[str, Any]]:
    path = _cache_path(ticker, field_group)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def fetch_price_multi_source(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    if not refresh:
        cached = _read_cache(symbol, "price")
        if cached:
            return cached

    quotes: List[Dict[str, Any]] = []
    try:
        from src.data.multi_source_market_data import fetch_quotes_multi

        for q in fetch_quotes_multi(symbol):
            quotes.append(
                {
                    "source": q.source,
                    "price": q.price,
                    "timestamp": q.timestamp,
                    "status": "ok" if q.price else "ERROR",
                }
            )
    except Exception as exc:
        quotes.append({"source": "multi_source_market_data", "status": "ERROR", "error": str(exc)})

    point = score_price_agreement(quotes, ticker=symbol)
    payload = {
        "ticker": symbol,
        "field_group": "price",
        "quotes": quotes,
        "corroborated": point.to_dict(),
        "status": point.agreement_status,
    }
    payload["cache_path"] = _write_cache_meta(symbol, "price", payload)
    return payload


def fetch_ohlcv_multi_source(ticker: str, *, period: str = "3mo", refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    if not refresh:
        cached = _read_cache(symbol, "ohlcv")
        if cached:
            return cached

    attempts: List[str] = []
    closes: Dict[str, float] = {}
    stale: List[str] = []
    try:
        from src.data.multi_source_market_data import fetch_ohlcv_multi

        df, meta = fetch_ohlcv_multi(symbol, period=period, prefer_cache=not refresh)
        src = str(meta.source or "unknown")
        attempts.append(src)
        if df is not None and not df.empty:
            closes[src] = float(df["Close"].iloc[-1])
        if meta.stale_cache_warning:
            stale.append(src)
        if meta.missing_bars:
            attempts.append("MISSING")
    except Exception as exc:
        attempts.append(f"ERROR:{exc}")

    point = build_corroborated_point(
        field_name="ohlcv_history",
        ticker=symbol,
        source_values=closes,
        stale_sources=stale,
        failed_sources=[a for a in attempts if a.startswith("ERROR")],
        critical_for_hc=True,
    )
    payload = {
        "ticker": symbol,
        "field_group": "ohlcv",
        "closes": closes,
        "attempts": attempts,
        "corroborated": point.to_dict(),
        "status": point.agreement_status,
    }
    payload["cache_path"] = _write_cache_meta(symbol, "ohlcv", payload)
    return payload


def fetch_fundamentals_multi_source(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    if not refresh:
        cached = _read_cache(symbol, "fundamentals")
        if cached:
            return cached

    values: Dict[str, Any] = {}
    failed: List[str] = []
    try:
        import yfinance as yf

        info = yf.Ticker(symbol).info or {}
        if info.get("symbol") or info.get("marketCap"):
            values["yahoo_finance"] = {
                "revenue_growth": info.get("revenueGrowth"),
                "profit_margin": info.get("profitMargins"),
                "free_cashflow": info.get("freeCashflow"),
                "trailing_pe": info.get("trailingPE"),
            }
        else:
            failed.append("yahoo_finance")
    except Exception:
        failed.append("yahoo_finance")

    rev_growth_vals = {k: (v or {}).get("revenue_growth") for k, v in values.items() if isinstance(v, dict)}
    flat = {k: v for k, v in rev_growth_vals.items() if v is not None}
    point = score_fundamentals_agreement("revenue_growth", flat, ticker=symbol, failed_sources=failed)

    payload = {
        "ticker": symbol,
        "field_group": "fundamentals",
        "source_values": values,
        "corroborated": point.to_dict(),
        "status": point.agreement_status,
        "failed_sources": failed,
    }
    payload["cache_path"] = _write_cache_meta(symbol, "fundamentals", payload)
    return payload


def fetch_news_multi_source(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    payload = {"ticker": symbol, "field_group": "news", "items": [], "status": "Missing"}
    items: List[Dict[str, Any]] = []
    sources: List[str] = []

    try:
        from src.data_fetchers.news_fetcher import NewsDataFetcher

        nf = NewsDataFetcher()
        headlines = nf.fetch_headlines(symbol, limit=8)
        if headlines:
            items.extend(headlines)
            sources.append("newsapi")
    except Exception as exc:
        payload["newsapi_error"] = str(exc)[:160]

    if len(items) < 3:
        try:
            from datetime import date, timedelta

            from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

            end = date.today()
            start = end - timedelta(days=14)
            articles = FinnhubDataFetcher().get_company_news(symbol, start.isoformat(), end.isoformat())
            seen = {(i.get("headline") or i.get("title") or "")[:80].lower() for i in items}
            for article in articles or []:
                headline = str(article.get("headline") or "").strip()
                if not headline:
                    continue
                key = headline[:80].lower()
                if key in seen:
                    continue
                seen.add(key)
                ts = article.get("datetime")
                published = None
                if ts:
                    try:
                        published = datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
                    except (TypeError, ValueError, OSError):
                        published = str(ts)
                items.append(
                    {
                        "headline": headline,
                        "title": headline,
                        "summary": article.get("summary") or "",
                        "source": article.get("source") or "Finnhub",
                        "datetime": published,
                        "publishedAt": published,
                        "url": article.get("url"),
                        "category": "news",
                    }
                )
                if len(items) >= 8:
                    break
            if articles:
                sources.append("finnhub")
        except Exception as exc:
            payload["finnhub_error"] = str(exc)[:160]

    if len(items) < 3:
        try:
            import yfinance as yf

            seen = {(i.get("headline") or i.get("title") or "")[:80].lower() for i in items}
            for entry in (yf.Ticker(symbol).news or [])[:10]:
                if not isinstance(entry, dict):
                    continue
                content = entry.get("content") if isinstance(entry.get("content"), dict) else entry
                headline = str(content.get("title") or entry.get("title") or "").strip()
                if not headline:
                    continue
                key = headline[:80].lower()
                if key in seen:
                    continue
                seen.add(key)
                provider = content.get("provider") if isinstance(content.get("provider"), dict) else {}
                published = content.get("pubDate") or content.get("displayTime")
                url = None
                for link_key in ("canonicalUrl", "clickThroughUrl"):
                    link = content.get(link_key)
                    if isinstance(link, dict) and link.get("url"):
                        url = link["url"]
                        break
                items.append(
                    {
                        "headline": headline,
                        "title": headline,
                        "summary": content.get("summary") or content.get("description") or "",
                        "source": provider.get("displayName") or "Yahoo Finance",
                        "datetime": published,
                        "publishedAt": published,
                        "url": url,
                        "category": "news",
                    }
                )
                if len(items) >= 8:
                    break
            if items and "yahoo" not in sources:
                sources.append("yahoo")
        except Exception as exc:
            payload["yahoo_error"] = str(exc)[:160]

    payload["items"] = items[:8]
    if len(items) >= 3:
        payload["status"] = "Confirmed" if len(sources) > 1 else "Single Source"
    elif items:
        payload["status"] = "Single Source"
    else:
        payload["status"] = "Missing"
    payload["sources"] = sources
    if refresh or not _read_cache(symbol, "news"):
        payload["cache_path"] = _write_cache_meta(symbol, "news", payload)
    return payload


def fetch_earnings_multi_source(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    payload = {"ticker": symbol, "field_group": "earnings", "events": [], "status": "Missing"}
    try:
        from datetime import datetime, timedelta

        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        fh = FinnhubDataFetcher()
        start = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
        end = (datetime.now() + timedelta(days=120)).strftime("%Y-%m-%d")
        cal = fh.get_earnings_calendar(symbol, start, end)
        payload["events"] = cal or []
        payload["status"] = "Single Source" if payload["events"] else "Missing"
    except Exception as exc:
        payload["status"] = "ERROR"
        payload["error"] = str(exc)
    if refresh or not _read_cache(symbol, "earnings"):
        payload["cache_path"] = _write_cache_meta(symbol, "earnings", payload)
    return payload


def fetch_options_multi_source(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    payload = {"ticker": symbol, "field_group": "options", "chain_available": False, "status": "Missing"}
    try:
        import yfinance as yf

        t = yf.Ticker(symbol)
        exp = list(getattr(t, "options", []) or [])
        payload["chain_available"] = bool(exp)
        payload["expirations"] = exp[:3]
        payload["status"] = "Single Source" if exp else "Missing"
        payload["manual_review_required"] = True
    except Exception as exc:
        payload["status"] = "ERROR"
        payload["error"] = str(exc)
    if refresh or not _read_cache(symbol, "options"):
        payload["cache_path"] = _write_cache_meta(symbol, "options", payload)
    return payload


def fetch_market_regime_multi_source(*, refresh: bool = False) -> Dict[str, Any]:
    payload = {"field_group": "market_regime", "benchmarks": {}, "status": "Missing"}
    for sym in ("SPY", "QQQ", "^VIX"):
        try:
            ohlcv = fetch_ohlcv_multi_source(sym, refresh=refresh)
            payload["benchmarks"][sym] = ohlcv.get("corroborated") or ohlcv
        except Exception as exc:
            payload["benchmarks"][sym] = {"status": "ERROR", "error": str(exc)}
    payload["status"] = "Usable" if payload["benchmarks"] else "Missing"
    return payload


def multi_source_check_ticker(ticker: str, *, refresh: bool = False) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    price = fetch_price_multi_source(symbol, refresh=refresh)
    ohlcv = fetch_ohlcv_multi_source(symbol, refresh=refresh)
    fund = fetch_fundamentals_multi_source(symbol, refresh=refresh)
    news = fetch_news_multi_source(symbol, refresh=refresh)
    earn = fetch_earnings_multi_source(symbol, refresh=refresh)
    opts = fetch_options_multi_source(symbol, refresh=refresh)

    from src.data.corroborated_data import CorroboratedDataPoint

    points = []
    for block in (price, ohlcv, fund):
        c = block.get("corroborated") or {}
        if c:
            points.append(CorroboratedDataPoint(**{k: c[k] for k in CorroboratedDataPoint.__dataclass_fields__ if k in c}))

    agreement = build_source_agreement_report({"ticker": symbol}, corroborated_points=points)
    return {
        "ticker": symbol,
        "price": price,
        "ohlcv": ohlcv,
        "fundamentals": fund,
        "news": news,
        "earnings": earn,
        "options": opts,
        "source_agreement": agreement,
    }


def refresh_multi_source_data_safe(tickers: List[str]) -> Dict[str, Any]:
    """Refresh only when explicitly requested — respects rate limits via cache layer."""
    results = []
    for t in tickers:
        try:
            results.append(multi_source_check_ticker(t, refresh=True))
        except Exception as exc:
            results.append({"ticker": t.upper(), "status": "ERROR", "error": str(exc)})
    return {"tickers": results, "refreshed": len(results)}
