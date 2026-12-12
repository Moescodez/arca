"""Query helpers for earnings history cache."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from src.data.earnings_history.cache import is_stale, load_earnings_history_cache
from src.data.earnings_history.refresh import refresh_earnings_history_for_ticker


def load_earnings_history(ticker: str) -> Optional[Dict[str, Any]]:
    return load_earnings_history_cache(ticker.upper().strip())


def get_earnings_events(
    ticker: str,
    *,
    past_only: bool = True,
    refresh_if_stale: bool = True,
    force_refresh: bool = False,
) -> Tuple[List[Dict[str, Any]], List[str], bool]:
    """
    Return merged earnings events for a ticker.
    Returns (events, warnings, from_cache).
    """
    sym = ticker.upper().strip()
    cached = load_earnings_history_cache(sym)

    if force_refresh or (refresh_if_stale and is_stale(cached)):
        payload = refresh_earnings_history_for_ticker(sym, force=force_refresh)
        events = payload.get("past_events") if past_only else payload.get("events") or []
        return list(events), list(payload.get("warnings") or []), False

    if cached:
        key = "past_events" if past_only else "events"
        events = list(cached.get(key) or [])
        if past_only and not events:
            events = [
                e
                for e in cached.get("events") or []
                if _parse_date(e.get("earnings_date")) and _parse_date(e["earnings_date"]) <= datetime.now().date()
            ]
        return events, list(cached.get("warnings") or []), True

    payload = refresh_earnings_history_for_ticker(sym)
    events = payload.get("past_events") if past_only else payload.get("events") or []
    return list(events), list(payload.get("warnings") or []), False


def get_last_earnings_date(ticker: str, *, refresh_if_stale: bool = True) -> Optional[str]:
    sym = ticker.upper().strip()
    cached = load_earnings_history_cache(sym)
    if refresh_if_stale and is_stale(cached):
        cached = refresh_earnings_history_for_ticker(sym)
    if cached and cached.get("last_earnings_date"):
        return str(cached["last_earnings_date"])[:10]
    events, _, _ = get_earnings_events(sym, past_only=True, refresh_if_stale=False)
    if events:
        return str(events[-1].get("earnings_date"))[:10]
    return None


def get_next_earnings_date(ticker: str, *, refresh_if_stale: bool = True) -> Optional[str]:
    sym = ticker.upper().strip()
    cached = load_earnings_history_cache(sym)
    if refresh_if_stale and is_stale(cached):
        cached = refresh_earnings_history_for_ticker(sym)
    if cached and cached.get("next_earnings_date"):
        return str(cached["next_earnings_date"])[:10]
    return None


def earnings_context_from_history(ticker: str) -> Dict[str, Any]:
    """Shape compatible with fetch_earnings_context / catalyst bridge."""
    sym = ticker.upper().strip()
    cached = load_earnings_history_cache(sym)
    if is_stale(cached):
        cached = refresh_earnings_history_for_ticker(sym)
    if not cached or not cached.get("event_count"):
        return {"available": False, "source": "missing"}
    return {
        "ticker": sym,
        "available": True,
        "source": "earnings_history_cache",
        "last_earnings_date": cached.get("last_earnings_date"),
        "next_earnings_date": cached.get("next_earnings_date"),
        "past_event_count": cached.get("past_event_count", 0),
        "backtest_ready": cached.get("backtest_ready", False),
    }


def _parse_date(raw: Any) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
