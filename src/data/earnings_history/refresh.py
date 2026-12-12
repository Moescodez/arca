"""Refresh persistent earnings history cache."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from src.data.earnings_history.cache import write_earnings_history_cache
from src.data.earnings_history.merge import merge_earnings_event_sources, seed_events_from_runup_reports


def _split_past_future(events: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    today = datetime.now().date()
    past: List[Dict[str, Any]] = []
    future: List[Dict[str, Any]] = []
    for ev in events:
        try:
            d = datetime.strptime(str(ev.get("earnings_date", ""))[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if d <= today:
            past.append(ev)
        else:
            future.append(ev)
    return past, future


def refresh_earnings_history_for_ticker(
    ticker: str,
    *,
    force: bool = False,
    listing_date: Optional[date] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    all_events, warnings, source_counts = merge_earnings_event_sources(
        sym, listing_date=listing_date, include_future=True
    )

    if len(all_events) < 4:
        seeded = seed_events_from_runup_reports(sym)
        if seeded:
            warnings.append(f"Seeded {len(seeded)} events from earnings_runup report (live APIs sparse).")
            by_date = {e["earnings_date"]: e for e in all_events}
            for ev in seeded:
                by_date.setdefault(ev["earnings_date"], ev)
            all_events = sorted(by_date.values(), key=lambda x: x["earnings_date"])
            source_counts["runup_report_seed"] = len(seeded)

    past, future = _split_past_future(all_events)
    last_date = past[-1]["earnings_date"] if past else None
    next_date = future[0]["earnings_date"] if future else None

    payload: Dict[str, Any] = {
        "ticker": sym,
        "title": "Earnings History Cache",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "force_refresh": force,
        "event_count": len(all_events),
        "past_event_count": len(past),
        "future_event_count": len(future),
        "last_earnings_date": last_date,
        "next_earnings_date": next_date,
        "events": all_events,
        "past_events": past,
        "future_events": future,
        "source_counts": source_counts,
        "warnings": warnings,
        "research_only": True,
        "backtest_ready": len(past) >= 6,
    }
    write_earnings_history_cache(sym, payload)
    return payload


def refresh_earnings_history(
    tickers: Sequence[str],
    *,
    force: bool = False,
) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    for raw in tickers:
        sym = str(raw).upper().strip()
        if not sym:
            continue
        try:
            payload = refresh_earnings_history_for_ticker(sym, force=force)
            rows.append(
                {
                    "ticker": sym,
                    "status": "ok",
                    "past_events": payload.get("past_event_count", 0),
                    "future_events": payload.get("future_event_count", 0),
                    "last_earnings_date": payload.get("last_earnings_date"),
                    "next_earnings_date": payload.get("next_earnings_date"),
                    "backtest_ready": payload.get("backtest_ready"),
                }
            )
        except Exception as exc:
            rows.append({"ticker": sym, "status": "ERROR", "error": str(exc)[:120]})

    ready = sum(1 for r in rows if r.get("backtest_ready"))
    return {
        "title": "Earnings History Refresh",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "summary": f"{ready}/{len(rows)} tickers with ≥6 past earnings events (backtest-ready)",
    }
