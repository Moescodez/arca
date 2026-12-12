"""DATAFILL1 — price corroboration refresh."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from src.data.datafill.report_utils import write_report
from src.data.multi_source_fetcher import fetch_price_multi_source, fetch_ohlcv_multi_source


def _price_sanity(ticker: str, price_payload: Dict[str, Any], ohlcv_payload: Dict[str, Any]) -> Dict[str, Any]:
    corroborated = price_payload.get("corroborated") or {}
    canonical = corroborated.get("canonical_value")
    flags: List[str] = []
    suspicious = False
    try:
        price = float(canonical) if canonical is not None else None
    except (TypeError, ValueError):
        price = None
    if price is None or price <= 0:
        flags.append("price_missing_or_non_positive")
        suspicious = True
    closes = (ohlcv_payload.get("closes") or {})
    if price and closes:
        for src, close in closes.items():
            try:
                c = float(close)
                if c > 0 and abs(price - c) / c > 0.08:
                    flags.append(f"price_vs_close_mismatch:{src}")
                    suspicious = True
            except (TypeError, ValueError):
                continue
    agreement = corroborated.get("agreement_status") or price_payload.get("status")
    manual = suspicious or agreement in ("Conflict", "Missing") or corroborated.get("manual_review_required")
    return {
        "suspicious_price_flag": suspicious,
        "sanity_flags": flags,
        "manual_review_required": manual,
    }


def refresh_prices(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    rows = []
    for t in tickers:
        sym = t.upper().strip()
        try:
            price = fetch_price_multi_source(sym, refresh=True)
            ohlcv = fetch_ohlcv_multi_source(sym, refresh=safe)
            sanity = _price_sanity(sym, price, ohlcv)
            corroborated = price.get("corroborated") or {}
            rows.append(
                {
                    "ticker": sym,
                    "canonical_price": corroborated.get("canonical_value"),
                    "canonical_source": corroborated.get("canonical_source"),
                    "source_values": corroborated.get("source_values") or {},
                    "source_timestamps": corroborated.get("source_timestamps") or {},
                    "agreement_status": corroborated.get("agreement_status") or price.get("status"),
                    "confidence_score": corroborated.get("confidence_score"),
                    "stale_sources": corroborated.get("stale_sources") or [],
                    "failed_sources": corroborated.get("failed_sources") or price.get("failed_sources") or [],
                    **sanity,
                }
            )
        except Exception as exc:
            rows.append({"ticker": sym, "status": "ERROR", "error": str(exc)[:120], "manual_review_required": True})
    return {
        "title": "Price Corroboration (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "summary": f"{len(rows)} tickers refreshed",
    }


def write_price_corroboration_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for r in payload.get("tickers") or []:
        md.append(
            f"- **{r.get('ticker')}** | price={r.get('canonical_price', '—')} | "
            f"agreement={r.get('agreement_status', '—')} | suspicious={r.get('suspicious_price_flag', False)}"
        )
    return write_report("price_corroboration", payload, md_lines=md)
