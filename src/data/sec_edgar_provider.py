"""
DATAFILL1 — SEC EDGAR provider wrapper for filing refresh pipeline.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.provider_interface import make_response

ROOT = Path(__file__).resolve().parents[2]
SEC_CACHE = ROOT / "data" / "cache" / "sec"
REPORTS = ROOT / "reports"


def _user_agent_configured() -> bool:
    return bool(os.getenv("SEC_EDGAR_USER_AGENT", "").strip())


def refresh_sec_filings_for_ticker(ticker: str, *, safe: bool = True) -> Dict[str, Any]:
    """Fetch and cache SEC filing summary for one ticker."""
    symbol = ticker.upper().strip()
    SEC_CACHE.mkdir(parents=True, exist_ok=True)

    if not _user_agent_configured():
        payload = {
            "ticker": symbol,
            "sec_status": "KEY_MISSING",
            "manual_review_required": True,
            "setup_warning": "Set SEC_EDGAR_USER_AGENT in .env — manual review required",
            "filings_found": 0,
        }
        path = SEC_CACHE / f"{symbol}_sec_summary.json"
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return payload

    try:
        from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_context, fetch_sec_filing_hints, resolve_cik

        ctx = fetch_sec_filing_context(symbol, include_excerpt=False)
        hints = fetch_sec_filing_hints(symbol)
        resolved_cik, _ = resolve_cik(symbol)
    except Exception as exc:
        payload = {
            "ticker": symbol,
            "sec_status": "ERROR",
            "error": str(exc)[:200],
            "filings_found": 0,
            "manual_review_required": True,
        }
        path = SEC_CACHE / f"{symbol}_sec_summary.json"
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return payload

    recent: List[Dict[str, str]] = []
    for label, date_attr in (("10-K", "latest_10k_date"), ("10-Q", "latest_10q_date"), ("8-K", "latest_8k_date")):
        dt = getattr(ctx, date_attr, None) if hasattr(ctx, date_attr) else None
        if dt:
            recent.append({"form": label, "filing_date": dt})

    payload = {
        "ticker": symbol,
        "cik": getattr(ctx, "cik", None) or hints.get("cik") or resolved_cik,
        "company_name": getattr(ctx, "company_name", None) or hints.get("company_name"),
        "latest_10k_date": getattr(ctx, "latest_10k_date", None),
        "latest_10q_date": getattr(ctx, "latest_10q_date", None),
        "latest_8k_date": getattr(ctx, "latest_8k_date", None),
        "recent_filings": recent[:10],
        "filing_urls": [f.get("url") for f in recent if f.get("url")][:5],
        "company_facts_available": bool(hints.get("has_submissions")),
        "facts_extracted": bool(recent),
        "sec_status": "OK" if recent else "NO_FILINGS",
        "sec_reason": getattr(ctx, "reason", None),
        "filings_found": len(recent),
        "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "manual_review_required": not recent,
    }
    path = SEC_CACHE / f"{symbol}_sec_summary.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["cache_path"] = str(path)
    return payload


def run_refresh_sec_filings(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    results = []
    for t in tickers:
        try:
            results.append(refresh_sec_filings_for_ticker(t, safe=safe))
        except Exception as exc:
            results.append({"ticker": t.upper(), "sec_status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "SEC Filings Refresh (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "user_agent_configured": _user_agent_configured(),
        "tickers": results,
        "summary": f"{sum(1 for r in results if r.get('filings_found', 0))} tickers with filings",
    }


def write_sec_filings_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    js = REPORTS / f"sec_filings_refresh_{ts}.json"
    md = REPORTS / f"sec_filings_refresh_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    if not payload.get("user_agent_configured"):
        lines.append("⚠️ SEC_EDGAR_USER_AGENT missing — manual review required")
        lines.append("")
    for r in payload.get("tickers") or []:
        lines.append(
            f"- **{r.get('ticker')}** | {r.get('sec_status')} | filings={r.get('filings_found', 0)} | "
            f"CIK={r.get('cik', '—')}"
        )
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(js), "markdown": str(md)}
