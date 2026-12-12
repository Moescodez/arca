"""DATAFILL1 — catalyst and earnings refresh."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report

ROOT = Path(__file__).resolve().parents[3]
CATALYST_CACHE = ROOT / "data" / "cache" / "catalysts"


def _dedupe_headlines(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out = []
    for item in items:
        key = (item.get("title") or item.get("headline") or "")[:80].lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _last_past_earnings_date(events: List[Dict[str, Any]]) -> Optional[str]:
    """Most recent earnings on or before today from Finnhub calendar rows."""
    from datetime import date, datetime

    today = date.today()
    past: List[date] = []
    for ev in events or []:
        raw = ev.get("date") or ev.get("earningsDate") or ev.get("reportDate")
        if not raw:
            continue
        try:
            dt = datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if dt <= today:
            past.append(dt)
    if not past:
        return None
    return max(past).isoformat()


def refresh_catalysts_for_ticker(ticker: str, *, safe: bool = True) -> Dict[str, Any]:
    CATALYST_CACHE.mkdir(parents=True, exist_ok=True)
    sym = ticker.upper().strip()
    news: List[Dict[str, Any]] = []
    earnings: List[Dict[str, Any]] = []
    failed: List[str] = []
    manual_notes: List[str] = []

    try:
        from src.data.multi_source_fetcher import fetch_earnings_multi_source, fetch_news_multi_source

        if safe:
            earn = fetch_earnings_multi_source(sym, refresh=True)
            earnings = earn.get("events") or []
            if earn.get("status") == "ERROR":
                failed.append("earnings")
            news_payload = fetch_news_multi_source(sym, refresh=True)
            news = news_payload.get("items") or []
            if news_payload.get("status") == "ERROR":
                failed.append("news")
    except Exception as exc:
        failed.append(str(exc)[:80])

    try:
        from src.strategy.quartr_research import get_latest_quartr_note

        q = get_latest_quartr_note(sym)
        if q:
            manual_notes.append("quartr_manual")
    except Exception:
        pass

    news = _dedupe_headlines(news)
    source_count = sum(1 for x in (news, earnings, manual_notes) if x)
    from datetime import date, datetime as dt

    today = date.today()
    future_dates: List[date] = []
    for ev in earnings:
        raw = ev.get("date") or ev.get("earningsDate") or ev.get("reportDate")
        if not raw:
            continue
        try:
            d = dt.strptime(str(raw)[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if d > today:
            future_dates.append(d)
    payload = {
        "ticker": sym,
        "next_earnings_date": min(future_dates).isoformat() if future_dates else None,
        "last_earnings_date": _last_past_earnings_date(earnings),
        "earnings_events": earnings[:5],
        "major_news": news[:8],
        "manual_quartr_notes": bool(manual_notes),
        "source_count": source_count,
        "single_source_warning": source_count <= 1,
        "stale_warning": not news and not earnings,
        "catalyst_confidence": "Low" if source_count <= 1 else "Medium",
        "failed_sources": failed,
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    if not payload.get("next_earnings_date") or not payload.get("last_earnings_date"):
        try:
            from src.data.earnings_history.queries import earnings_context_from_history

            hist = earnings_context_from_history(sym)
            if hist.get("available"):
                if not payload.get("next_earnings_date"):
                    payload["next_earnings_date"] = hist.get("next_earnings_date")
                if not payload.get("last_earnings_date"):
                    payload["last_earnings_date"] = hist.get("last_earnings_date")
                payload["earnings_history_backfill"] = True
        except Exception:
            pass
    path = CATALYST_CACHE / f"{sym}_catalysts_normalized.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["cache_path"] = str(path)
    return payload


def refresh_catalysts(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    rows = []
    for t in tickers:
        try:
            rows.append(refresh_catalysts_for_ticker(t, safe=safe))
        except Exception as exc:
            rows.append({"ticker": t.upper(), "status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "Catalyst Refresh (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "summary": f"{len(rows)} tickers refreshed",
    }


def load_catalyst_cache(ticker: str) -> Optional[Dict[str, Any]]:
    path = CATALYST_CACHE / f"{ticker.upper()}_catalysts_normalized.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_catalyst_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for r in payload.get("tickers") or []:
        md.append(
            f"- **{r.get('ticker')}** | sources={r.get('source_count', 0)} | "
            f"earnings={r.get('next_earnings_date', '—')} | news={len(r.get('major_news') or [])}"
        )
    return write_report("catalyst_refresh", payload, md_lines=md)
