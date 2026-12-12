"""
Unified market data service — precise OHLCV + best-available live quote.

Research-only. Does not execute trades.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

import pandas as pd

from configs.data_policy import (
    LIVE_VS_CLOSE_BAD_PCT,
    LIVE_VS_CLOSE_WARN_PCT,
    OHLCV_ADJUSTMENT,
    SCAN_CACHE_TTL_SECONDS,
    STALE_BAR_BAD_DAYS,
    STALE_BAR_WARN_DAYS,
)
from src.data_fetchers.price_verification import (
    PRICE_SOURCE_ADJUSTED_CLOSE,
    resolve_current_price,
)
from configs.scan_performance import SCAN_OHLCV_TIMEOUT_SEC, SCAN_QUOTE_TIMEOUT_SEC
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.utils.time_bounded import call_with_timeout

FreshnessLabel = Literal["realtime", "recent", "delayed", "stale", "missing"]


@dataclass
class MarketDataSnapshot:
    ticker: str
    ohlcv: pd.DataFrame
    last_bar_date: Optional[str] = None
    last_bar_close: Optional[float] = None
    live_price: Optional[float] = None
    live_quote_source: Optional[str] = None
    live_quote_timestamp: Optional[str] = None
    current_price: Optional[float] = None
    price_basis: str = PRICE_SOURCE_ADJUSTED_CLOSE
    ohlcv_source: str = "yahoo"
    ohlcv_period: str = "3mo"
    ohlcv_interval: str = "1d"
    ohlcv_source_attempted: str = "yahoo"
    ohlcv_failure_reason: Optional[str] = None
    ohlcv_fallback_used: Optional[str] = None
    quote_available: bool = False
    ohlcv_adjustment_policy: str = OHLCV_ADJUSTMENT
    quote_vs_close_pct: Optional[float] = None
    bar_age_days: Optional[int] = None
    data_freshness: FreshnessLabel = "missing"
    market_session_phase: Optional[str] = None
    market_session_label: Optional[str] = None
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "last_bar_date": self.last_bar_date,
            "last_bar_close": self.last_bar_close,
            "live_price": self.live_price,
            "live_quote_source": self.live_quote_source,
            "live_quote_timestamp": self.live_quote_timestamp,
            "current_price": self.current_price,
            "price_basis": self.price_basis,
            "price_source": self.price_basis,
            "ohlcv_source": self.ohlcv_source,
            "ohlcv_period": self.ohlcv_period,
            "ohlcv_interval": self.ohlcv_interval,
            "ohlcv_source_attempted": self.ohlcv_source_attempted,
            "ohlcv_failure_reason": self.ohlcv_failure_reason,
            "ohlcv_fallback_used": self.ohlcv_fallback_used,
            "quote_available": self.quote_available,
            "ohlcv_adjustment_policy": self.ohlcv_adjustment_policy,
            "quote_vs_close_pct": self.quote_vs_close_pct,
            "bar_age_days": self.bar_age_days,
            "data_freshness": self.data_freshness,
            "market_session_phase": self.market_session_phase,
            "market_session_label": self.market_session_label,
            "warnings": list(self.warnings),
        }

    def console_failure_line(self) -> str:
        from src.data.market_data_health import format_data_failure_line

        return format_data_failure_line(
            ticker=self.ticker,
            ohlcv_source_attempted=self.ohlcv_source_attempted,
            period=self.ohlcv_period,
            interval=self.ohlcv_interval,
            reason=self.ohlcv_failure_reason or "unknown",
            fallback_used=self.ohlcv_fallback_used,
            quote_available=self.quote_available,
            quote_source=self.live_quote_source,
        )


class MarketDataService:
    """Fetch OHLCV and live quotes with consistent price selection policy."""

    def __init__(self, *, cache_ttl: int = SCAN_CACHE_TTL_SECONDS):
        self._yahoo = YahooDataFetcher(cache_ttl=cache_ttl)
        self._quote_fetchers = []
        try:
            from src.data_fetchers.polygon_fetcher import PolygonDataFetcher

            if os.getenv("MASSIVE_API_KEY", "").strip():
                self._quote_fetchers.append(
                    PolygonDataFetcher(
                        api_key=os.getenv("MASSIVE_API_KEY", ""),
                        base_url="https://api.massive.com",
                        source_name="massive",
                    )
                )
            if os.getenv("POLYGON_API_KEY", "").strip():
                self._quote_fetchers.append(
                    PolygonDataFetcher(
                        api_key=os.getenv("POLYGON_API_KEY", ""),
                        base_url="https://api.polygon.io",
                        source_name="polygon",
                    )
                )
        except Exception:
            self._quote_fetchers = []

    def clear_cache(self) -> None:
        self._yahoo._cache.clear()
        self._yahoo._cache_time.clear()

    def fetch(
        self,
        ticker: str,
        *,
        period: str = "3mo",
        interval: str = "1d",
        prefer_live: bool = True,
    ) -> MarketDataSnapshot:
        symbol = ticker.upper().strip()
        from src.utils.market_session import effective_prefer_live, get_market_session, quote_basis_label

        session = get_market_session()
        use_live = effective_prefer_live(prefer_live)
        snap = MarketDataSnapshot(
            ticker=symbol,
            ohlcv=pd.DataFrame(),
            ohlcv_period=period,
            ohlcv_interval=interval,
            market_session_phase=session.phase.value,
            market_session_label=session.label,
        )

        def _fetch_ohlcv():
            from src.data.multi_source_market_data import fetch_ohlcv_multi

            df, ohlcv_meta = fetch_ohlcv_multi(symbol, period, interval, prefer_cache=True)
            if df is not None and not df.empty:
                from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta

                return OhlcvFetchMeta(
                    ticker=symbol,
                    period=period,
                    interval=interval,
                    source=ohlcv_meta.source,
                    dataframe=df,
                    attempts=ohlcv_meta.source_attempts,
                    reason=None if not ohlcv_meta.missing_bars else "empty_after_multi_source",
                )
            return self._yahoo.get_data_with_meta(symbol, period, interval)

        meta = call_with_timeout(_fetch_ohlcv, SCAN_OHLCV_TIMEOUT_SEC, default=None)
        if meta is None:
            from src.data_fetchers.yahoo_fetcher import OhlcvFetchMeta

            meta = OhlcvFetchMeta(
                ticker=symbol,
                period=period,
                interval=interval,
                source="yahoo",
                dataframe=pd.DataFrame(),
                reason="ohlcv_fetch_timeout",
                attempts=["yahoo (timeout)"],
            )
        df = meta.dataframe
        snap.ohlcv = df
        snap.ohlcv_source = meta.source
        snap.ohlcv_source_attempted = " → ".join(meta.attempts) if meta.attempts else meta.source
        snap.ohlcv_period = meta.period
        snap.ohlcv_fallback_used = meta.fallback_used

        if df.empty:
            snap.data_freshness = "missing"
            snap.ohlcv_failure_reason = meta.reason or "yahoo returned empty OHLCV"
            if meta.reason == "ohlcv_fetch_timeout":
                snap.ohlcv_failure_reason = "ohlcv fetch timed out"
            snap.warnings.append(meta.failure_message(symbol))
            live_price, live_source, live_ts = (
                self._fetch_live_quote(symbol) if use_live else (None, None, None)
            )
            snap.live_price = live_price
            snap.live_quote_source = live_source
            snap.live_quote_timestamp = live_ts
            snap.quote_available = bool(live_price and live_price > 0)
            if snap.quote_available:
                snap.warnings.append(
                    f"{symbol}: live quote available ({live_source}) but OHLCV missing — scan skipped"
                )
            return snap

        close, close_source = resolve_current_price(df)
        snap.last_bar_close = close
        snap.last_bar_date = str(df.index[-1])[:10]
        snap.ohlcv_adjustment_policy = str(df.attrs.get("ohlcv_adjustment", OHLCV_ADJUSTMENT))
        snap.bar_age_days = _bar_age_days(df)

        live_price: Optional[float] = None
        live_source: Optional[str] = None
        live_ts: Optional[str] = None

        if prefer_live:
            live_price, live_source, live_ts = self._fetch_live_quote(symbol) if use_live else (None, None, None)

        snap.live_price = live_price
        snap.live_quote_source = live_source
        snap.live_quote_timestamp = live_ts
        snap.quote_available = bool(live_price and live_price > 0)

        chosen, basis, vs_close = _choose_current_price(
            close, live_price, live_source, last_bar_date=snap.last_bar_date
        )
        if not use_live and close is not None:
            chosen, basis, vs_close = close, quote_basis_label(session), 0.0
        snap.current_price = chosen
        snap.price_basis = basis
        snap.quote_vs_close_pct = vs_close

        snap.data_freshness = _classify_freshness(
            bar_age_days=snap.bar_age_days,
            live_source=live_source if use_live else None,
            quote_vs_close_pct=vs_close,
            last_bar_date=snap.last_bar_date,
        )

        if vs_close is not None:
            if vs_close >= LIVE_VS_CLOSE_BAD_PCT:
                snap.warnings.append(
                    f"Live quote differs from last close by {vs_close:.2f}% — verify before trading"
                )
            elif vs_close >= LIVE_VS_CLOSE_WARN_PCT:
                snap.warnings.append(
                    f"Live quote differs from last close by {vs_close:.2f}%"
                )

        if snap.bar_age_days is not None and not _bar_is_session_current(snap.last_bar_date):
            if snap.bar_age_days >= STALE_BAR_BAD_DAYS:
                snap.warnings.append(f"Last OHLCV bar is {snap.bar_age_days} days old (stale)")
            elif snap.bar_age_days >= STALE_BAR_WARN_DAYS:
                snap.warnings.append(f"Last OHLCV bar is {snap.bar_age_days} days old")

        if live_source in (None, "failed") and use_live:
            snap.warnings.append("No live quote available — using last adjusted close")
        elif not use_live and session.uses_last_close:
            snap.warnings.append(f"Market closed ({session.phase.value}) — using last session close")

        if close is None:
            snap.data_freshness = "missing"
            snap.warnings.append("Last bar close missing")

        try:
            from src.data.multi_source_market_data import enrich_snapshot_provenance

            provenance = enrich_snapshot_provenance(snap)
            snap.__dict__.update({k: v for k, v in provenance.items() if k not in snap.__dict__})
        except Exception:
            pass

        return snap

    def _fetch_live_quote(self, ticker: str) -> tuple[Optional[float], Optional[str], Optional[str]]:
        result = call_with_timeout(
            lambda: self._fetch_live_quote_inner(ticker),
            SCAN_QUOTE_TIMEOUT_SEC,
            default=(None, None, None),
        )
        return result if result is not None else (None, None, None)

    def _fetch_live_quote_inner(self, ticker: str) -> tuple[Optional[float], Optional[str], Optional[str]]:
        for fetcher in self._quote_fetchers:
            if getattr(fetcher, "is_disabled", None) is True:
                continue
            try:
                q = fetcher.get_realtime_quote(ticker)
                last = _safe_float(q.get("last"))
                source = str(q.get("source") or "")
                if last and last > 0 and source in ("massive", "polygon"):
                    ts = _format_polygon_ts(q.get("timestamp"))
                    return last, f"{source}_snapshot", ts
            except Exception:
                continue

        yq = self._yahoo.get_live_quote(ticker)
        price = _safe_float(yq.get("price"))
        source = yq.get("source")
        if price and price > 0 and source:
            return price, str(source), datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        return None, None, None


def refresh_record_live_price(record: Dict[str, Any]) -> Dict[str, Any]:
    """Refresh current_price from live quote during market hours (fixes stale daily bar)."""
    from src.utils.market_session import get_market_session

    if not get_market_session().prefer_live_quotes:
        return record
    ticker = str(record.get("ticker") or "").upper().strip()
    if not ticker:
        return record
    svc = MarketDataService(cache_ttl=1)
    snap = svc.fetch(ticker, period="3mo", interval="1d", prefer_live=True)
    if not snap.current_price or snap.current_price <= 0:
        return record
    rec = dict(record)
    rec["current_price"] = snap.current_price
    rec["price_basis"] = snap.price_basis
    rec["price_source"] = snap.price_basis
    rec["live_price"] = snap.live_price
    rec["last_bar_close"] = snap.last_bar_close
    rec["last_bar_date"] = snap.last_bar_date
    rec["data_freshness"] = snap.data_freshness
    rec["quote_available"] = snap.quote_available
    rec["market_session_phase"] = snap.market_session_phase
    meta = dict(rec.get("datafill_enrichment") or {})
    meta["live_price_refreshed_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    meta["quote_vs_close_pct"] = snap.quote_vs_close_pct
    rec["datafill_enrichment"] = meta
    return rec


def _choose_current_price(
    last_close: Optional[float],
    live_price: Optional[float],
    live_source: Optional[str],
    *,
    last_bar_date: Optional[str] = None,
) -> tuple[Optional[float], str, Optional[float]]:
    from src.utils.market_session import get_market_session

    prefer_live = get_market_session().prefer_live_quotes
    bar_stale = bool(last_bar_date) and not _bar_is_session_current(last_bar_date)

    if last_close is None or last_close <= 0:
        if live_price and live_price > 0:
            return live_price, str(live_source or "live_quote"), None
        return None, "missing", None

    if live_price is None or live_price <= 0:
        return last_close, PRICE_SOURCE_ADJUSTED_CLOSE, 0.0

    delta_pct = abs(live_price - last_close) / last_close * 100

    # During live session the daily bar may still be prior close — trust the quote.
    if prefer_live and bar_stale:
        return live_price, f"{live_source or 'live'}_stale_bar_live", round(delta_pct, 4)

    if delta_pct <= LIVE_VS_CLOSE_WARN_PCT:
        return live_price, f"{live_source or 'live'}_blended", round(delta_pct, 4)

    if delta_pct <= LIVE_VS_CLOSE_BAD_PCT:
        return live_price, f"{live_source or 'live'}_with_warning", round(delta_pct, 4)

    if prefer_live:
        return live_price, f"{live_source or 'live'}_large_move_override", round(delta_pct, 4)

    return last_close, PRICE_SOURCE_ADJUSTED_CLOSE, round(delta_pct, 4)


def _bar_is_session_current(last_bar_date: Optional[str]) -> bool:
    from src.utils.market_session import is_daily_bar_current

    return is_daily_bar_current(last_bar_date)


def _classify_freshness(
    *,
    bar_age_days: Optional[int],
    live_source: Optional[str],
    quote_vs_close_pct: Optional[float],
    last_bar_date: Optional[str] = None,
) -> FreshnessLabel:
    from src.utils.market_session import get_market_session

    if live_source and get_market_session().prefer_live_quotes and last_bar_date and not _bar_is_session_current(last_bar_date):
        if live_source in ("polygon_snapshot", "massive_snapshot"):
            return "realtime"
        return "recent"
    if bar_age_days is None:
        return "missing"
    if last_bar_date and _bar_is_session_current(last_bar_date):
        if live_source in ("polygon_snapshot", "massive_snapshot"):
            return "realtime"
        if live_source and (quote_vs_close_pct or 0) <= LIVE_VS_CLOSE_WARN_PCT:
            return "realtime"
        return "recent"
    if bar_age_days >= STALE_BAR_BAD_DAYS:
        return "stale"
    if live_source in ("polygon_snapshot", "massive_snapshot") and bar_age_days <= 1:
        return "realtime"
    if live_source and bar_age_days <= 1 and (quote_vs_close_pct or 0) <= LIVE_VS_CLOSE_WARN_PCT:
        return "realtime"
    if bar_age_days <= STALE_BAR_WARN_DAYS:
        return "recent"
    if bar_age_days <= STALE_BAR_BAD_DAYS:
        return "delayed"
    return "stale"


def _bar_age_days(df: pd.DataFrame) -> Optional[int]:
    if df is None or df.empty:
        return None
    try:
        last = df.index[-1]
        if hasattr(last, "to_pydatetime"):
            last = last.to_pydatetime()
        if getattr(last, "tzinfo", None):
            last = last.replace(tzinfo=None)
        return max(0, (datetime.now() - last).days)
    except Exception:
        return None


def _format_polygon_ts(raw) -> Optional[str]:
    if not raw:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        ms = int(raw)
        if ms > 1_000_000_000_000:
            ms = ms // 1_000_000
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(microsecond=0).isoformat()
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def enrich_record_with_market_data(
    record: Dict[str, Any],
    snap: MarketDataSnapshot,
) -> Dict[str, Any]:
    """Attach unified market snapshot fields to a journal/opportunity record."""
    record["data_freshness"] = snap.data_freshness
    record["quote_vs_close_pct"] = snap.quote_vs_close_pct
    record["live_quote_source"] = snap.live_quote_source
    record["live_quote_timestamp"] = snap.live_quote_timestamp
    record["latest_bar_date"] = snap.last_bar_date or record.get("latest_bar_date")
    record["price_basis"] = snap.price_basis
    record["ohlcv_adjustment_policy"] = snap.ohlcv_adjustment_policy
    record["bar_age_days"] = snap.bar_age_days
    record["ohlcv_source"] = snap.ohlcv_source
    record["ohlcv_period"] = snap.ohlcv_period
    record["ohlcv_interval"] = snap.ohlcv_interval
    record["ohlcv_failure_reason"] = snap.ohlcv_failure_reason
    record["quote_available"] = snap.quote_available
    if snap.current_price is not None:
        record["current_price"] = snap.current_price
    if snap.last_bar_close is not None:
        record["latest_close"] = snap.last_bar_close
    record["price_source"] = snap.price_basis

    integrations = dict(record.get("data_integrations") or {})
    integrations["live_quote"] = snap.live_quote_source or "missing"
    integrations["fundamentals"] = record.get("data_sources", {}).get("fundamentals", "missing")
    integrations["earnings"] = record.get("data_sources", {}).get("earnings", "missing")
    record["data_integrations"] = integrations

    warnings = list(record.get("data_warnings") or [])
    for w in snap.warnings:
        if w not in warnings:
            warnings.append(w)
    record["data_warnings"] = warnings
    try:
        from src.data.multi_source_market_data import enrich_snapshot_provenance
        from src.data.source_confidence import attach_data_intelligence_to_record

        summary = enrich_snapshot_provenance(snap)
        attach_data_intelligence_to_record(record, summary)
    except Exception:
        pass
    return record


def _safe_float(value) -> Optional[float]:
    try:
        if value is None:
            return None
        val = float(value)
        if val != val:
            return None
        return val
    except (TypeError, ValueError):
        return None
