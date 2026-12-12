"""
Attach source confidence fields to scan records and analyst desks.
Does not override classifications or scoring weights.
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.data.fundamentals_source_agreement import analyze_fundamentals_sources
from src.data.macro_source_manager import build_macro_source_context
from src.data.news_source_reliability import analyze_news_sources
from src.data.document_source_manager import build_document_status


def attach_data_intelligence_to_record(record: Dict[str, Any], market_summary: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Merge market + desk-level source confidence into a ticker record."""
    ticker = (record.get("ticker") or "").upper()
    if market_summary:
        record.update(market_summary)

    fund = analyze_fundamentals_sources(record)
    record["fundamentals_source_confidence"] = fund.get("confidence_label")
    record["fundamentals_source_warnings"] = fund.get("warnings")
    record["fundamentals_primary_source"] = fund.get("primary_source")
    record["fundamentals_missing_sources"] = fund.get("missing_sources")
    record["fundamentals_agreement_status"] = fund.get("agreement_status")

    news = analyze_news_sources(record)
    record["news_source_confidence"] = news.get("confidence_label")
    record["news_warnings"] = news.get("warnings")
    record["catalyst_source_confidence"] = news.get("catalyst_confidence_label")
    record["news_skipped"] = news.get("news_skipped", False)

    macro = build_macro_source_context(record)
    record["macro_source_confidence"] = macro.get("macro_source_confidence")
    record["macro_missing_inputs"] = macro.get("macro_missing_inputs")

    docs = build_document_status([ticker]).get("tickers", {}).get(ticker, {})
    record["document_source_confidence"] = docs.get("document_source_confidence")
    record["documents_checked"] = docs.get("documents_checked")

    desks_used = _desks_data_sources(record)
    record["data_sources_used"] = desks_used
    board_confidence = _research_board_data_confidence(record, market_summary)
    record["research_board_data_confidence"] = board_confidence
    record["manual_verification_needed"] = (
        record.get("manual_verification_needed")
        or board_confidence in ("Low", "Insufficient")
        or fund.get("agreement_status") == "Conflict"
    )
    if record.get("manual_verification_needed"):
        q = list(record.get("questions_to_answer_before_deciding") or [])
        extra = "Data source confidence is low — manual verification required before relying on this research."
        if extra not in q:
            q.append(extra)
        record["questions_to_answer_before_deciding"] = q
    return record


def enrich_analyst_reports_with_sources(record: Dict[str, Any], reports: Dict[str, Any]) -> Dict[str, Any]:
    """Add source fields to each desk without changing scores."""
    common = {
        "data_sources_used": record.get("data_sources_used") or [],
        "source_confidence_score": record.get("source_confidence_score"),
        "source_agreement_status": record.get("source_agreement_status"),
        "source_warnings": record.get("source_warnings") or [],
        "missing_sources": record.get("fundamentals_missing_sources") or [],
        "cache_used": record.get("cache_used", False),
        "manual_verification_needed": record.get("manual_verification_needed", False),
    }
    for desk in ("fundamentals", "technical", "backtest", "catalyst_quartr", "options", "risk"):
        if desk in reports and isinstance(reports[desk], dict):
            reports[desk] = {**reports[desk], **common}
            if desk == "fundamentals":
                reports[desk]["fundamentals_agreement_status"] = record.get("fundamentals_agreement_status")
            if desk == "catalyst_quartr":
                reports[desk]["catalyst_source_confidence"] = record.get("catalyst_source_confidence")
    if "research_board" in reports and isinstance(reports["research_board"], dict):
        reports["research_board"]["data_confidence"] = record.get("research_board_data_confidence")
        reports["research_board"]["source_warnings"] = record.get("source_warnings") or []
    return reports


def _desks_data_sources(record: Dict[str, Any]) -> List[str]:
    sources = []
    for key in ("ohlcv_source", "price_source", "fundamentals_primary_source"):
        v = record.get(key)
        if v and v not in sources:
            sources.append(v)
    for s in record.get("fundamentals_sources") or []:
        if s not in sources:
            sources.append(s)
    if record.get("news_skipped"):
        sources.append("news_skipped_intentional")
    return sources


def _research_board_data_confidence(record: Dict[str, Any], market: Dict[str, Any] | None) -> str:
    score = (market or {}).get("source_confidence_score") or record.get("source_confidence_score") or 0
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = 0
    if score >= 75:
        return "High"
    if score >= 50:
        return "Medium"
    if score >= 25:
        return "Low"
    return "Insufficient"
