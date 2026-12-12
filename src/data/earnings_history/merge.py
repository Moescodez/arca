"""Merge earnings release-date sources into deduplicated event list."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple


def _to_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    try:
        from pandas import Timestamp

        return Timestamp(value).date()
    except Exception:
        return None


def merge_earnings_event_sources(
    ticker: str,
    *,
    listing_date: Optional[date] = None,
    include_future: bool = True,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, int]]:
    """Live merge from Alpha Vantage, Finnhub, Yahoo, Finnhub cache files."""
    from src.research.earnings_runup_study import (
        _alpha_vantage_earnings_events,
        _finnhub_earnings_events,
        _read_finnhub_cache_events,
        _yahoo_earnings_events,
    )

    warnings: List[str] = []
    today = datetime.now().date()
    start = listing_date or date(2020, 9, 1)

    alpha = _alpha_vantage_earnings_events(ticker)
    yahoo = _yahoo_earnings_events(ticker)
    finnhub = _finnhub_earnings_events(ticker, start, today + timedelta(days=120))
    cached_fh = _read_finnhub_cache_events(ticker)

    source_counts = {
        "alpha_vantage": len(alpha),
        "yahoo": len(yahoo),
        "finnhub_calendar": len(finnhub),
        "finnhub_cache": len(cached_fh),
    }

    if not any(source_counts.values()):
        warnings.append("No earnings release dates found from Alpha Vantage, Yahoo, or Finnhub calendar.")

    merged: Dict[str, Dict[str, Any]] = {}
    for ev in alpha + finnhub + cached_fh + yahoo:
        key = ev.get("earnings_date")
        if not key:
            continue
        if key not in merged:
            merged[key] = dict(ev)
            continue
        base = merged[key]
        for field, val in ev.items():
            if val is not None and val != "" and val != "unknown":
                if base.get(field) in (None, "", "unknown"):
                    base[field] = val
        sources = {base.get("source"), ev.get("source")}
        base["source"] = "+".join(sorted(s for s in sources if s))

    events = sorted(merged.values(), key=lambda x: x["earnings_date"])
    if include_future:
        return events, warnings, source_counts

    past = [e for e in events if _to_date(e.get("earnings_date")) and _to_date(e["earnings_date"]) <= today]
    if len(past) < len(events):
        warnings.append(f"Excluded {len(events) - len(past)} future/unscheduled calendar entries.")
    return past, warnings, source_counts


def seed_events_from_runup_reports(ticker: str) -> List[Dict[str, Any]]:
    """Import events from saved earnings_runup_*.json reports when live APIs are empty."""
    from configs.earnings_history import REPO_ROOT

    sym = ticker.upper().strip()
    reports = REPO_ROOT / "reports"
    out: Dict[str, Dict[str, Any]] = {}
    for path in sorted(reports.glob(f"earnings_runup_{sym}_*.json"), reverse=True):
        try:
            import json

            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for row in payload.get("events") or []:
            d = row.get("earnings_date")
            if not d:
                continue
            out.setdefault(
                d,
                {
                    "earnings_date": d,
                    "fiscal_quarter": row.get("fiscal_quarter"),
                    "fiscal_period_end": None,
                    "actual_release_timing": row.get("actual_release_timing") or "unknown",
                    "eps_actual": row.get("eps_actual"),
                    "eps_estimate": row.get("eps_estimate"),
                    "eps_surprise_pct": row.get("eps_surprise_pct"),
                    "revenue_actual": row.get("revenue_actual"),
                    "revenue_estimate": row.get("revenue_estimate"),
                    "source": "earnings_runup_report",
                    "seed_report": path.name,
                },
            )
        if out:
            break
    return sorted(out.values(), key=lambda x: x["earnings_date"])
