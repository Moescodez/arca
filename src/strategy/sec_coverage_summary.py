"""
Post-scan SEC EDGAR coverage summary — self-validation without manual CLI checks.
"""

from __future__ import annotations

from typing import Any, Dict, List


def build_sec_coverage_stats(ranked: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate SEC coverage by unique ticker (deduped from multi-category rows)."""
    by_ticker: Dict[str, Dict[str, Any]] = {}
    for rec in ranked:
        ticker = str(rec.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        existing = by_ticker.get(ticker)
        if existing is None or (
            rec.get("sec_filings_available") and not existing.get("sec_filings_available")
        ):
            by_ticker[ticker] = rec

    with_sec = sorted(t for t, r in by_ticker.items() if r.get("sec_filings_available"))
    with_fallback = sorted(t for t, r in by_ticker.items() if r.get("sec_catalyst_fallback"))
    missing = sorted(t for t, r in by_ticker.items() if not r.get("sec_filings_available"))

    return {
        "total_tickers": len(by_ticker),
        "sec_available_count": len(with_sec),
        "sec_fallback_count": len(with_fallback),
        "sec_missing_count": len(missing),
        "sec_available_tickers": with_sec,
        "sec_missing_tickers": missing,
    }


def format_sec_coverage_console(ranked: List[Dict[str, Any]]) -> str:
    stats = build_sec_coverage_stats(ranked)
    if not stats["total_tickers"]:
        return ""

    lines = [
        "",
        "SEC EDGAR COVERAGE (auto-validated)",
        f"Tickers: {stats['total_tickers']}",
        f"SEC filings available: {stats['sec_available_count']}",
        f"SEC catalyst fallback (no Quartr): {stats['sec_fallback_count']}",
        f"Missing SEC context: {stats['sec_missing_count']}",
    ]

    sample = stats["sec_available_tickers"][:8]
    if sample:
        suffix = "…" if len(stats["sec_available_tickers"]) > 8 else ""
        lines.append(f"Sample with SEC: {', '.join(sample)}{suffix}")

    if stats["sec_missing_count"] and stats["sec_missing_count"] <= 12:
        lines.append(f"Missing: {', '.join(stats['sec_missing_tickers'])}")
    elif stats["sec_missing_count"]:
        preview = ", ".join(stats["sec_missing_tickers"][:8])
        lines.append(f"Missing (sample): {preview}…")

    return "\n".join(lines)
