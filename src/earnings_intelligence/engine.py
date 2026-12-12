"""Earnings Intelligence engine — enrich scan records with Quartr-shaped fields."""

from __future__ import annotations

from typing import Any, Dict, Optional

from configs.earnings_intelligence import CONFIDENCE_LOW, SOURCE_EARNINGS_INTEL
from configs.quartr_research import SOURCE_QUARTR_MANUAL
from src.earnings_intelligence.cache import read_cache, write_cache
from src.earnings_intelligence.merge import merge_earnings_document
from src.earnings_intelligence.models import EarningsDocument


def build_earnings_document(ticker: str, record: Optional[Dict[str, Any]] = None, *, use_cache: bool = True) -> EarningsDocument:
    sym = ticker.upper().strip()
    # A newly imported human-supplied note is the highest-priority source and
    # must not be hidden by an older automated cache entry.
    if use_cache:
        from src.earnings_intelligence.providers.manual import fetch_manual_note

        if fetch_manual_note(sym):
            return merge_earnings_document(sym, record)
    if use_cache:
        cached = read_cache(sym)
        if cached and cached.get("available"):
            fields = {k: cached.get(k) for k in EarningsDocument.__dataclass_fields__}
            fields["field_provenance"] = cached.get("field_provenance") or {}
            fields["sources_used"] = cached.get("sources_used") or []
            return EarningsDocument(**fields)
    doc = merge_earnings_document(sym, record)
    write_cache(sym, doc.to_dict())
    return doc


def enrich_earnings_intelligence(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach full Quartr-equivalent + catalyst research fields to a scan record."""
    ticker = str(record.get("ticker") or "").upper().strip()
    if not ticker:
        return _empty_payload(record)

    from src.strategy.company_evaluation import is_etf_instrument

    if is_etf_instrument(ticker, record):
        return _etf_payload(record)

    doc = build_earnings_document(ticker, record, use_cache=True)
    if not doc.available:
        integrations = dict(record.get("data_integrations") or {})
        integrations["earnings_intelligence"] = "missing"
        integrations["quartr_research"] = integrations.get("quartr_research") or "missing"
        integrations["catalyst_research"] = "missing"
        return {
            "earnings_intelligence_available": False,
            "catalyst_research_available": False,
            "document_context_available": bool(record.get("sec_filings_available")),
            "quartr_summary_available": False,
            "quartr_research_summary": None,
            "data_integrations": integrations,
        }

    note = doc.to_quartr_note()
    integrations = dict(record.get("data_integrations") or {})
    integrations["earnings_intelligence"] = "available"
    integrations["catalyst_research"] = "available"
    integrations["quartr_research"] = "available" if doc.is_manual_override else "earnings_intelligence"

    source_label = SOURCE_QUARTR_MANUAL if doc.is_manual_override else SOURCE_EARNINGS_INTEL
    attribution = (
        f"Manual earnings notes override (high confidence)"
        if doc.is_manual_override
        else f"Earnings Intelligence: {', '.join(doc.sources_used)}"
    )

    result = {
        "earnings_intelligence_available": True,
        "catalyst_research_available": True,
        "catalyst_research_source": source_label,
        "catalyst_research_confidence": doc.confidence,
        "catalyst_research_summary": doc.research_summary,
        "catalyst_research_attribution": attribution,
        "catalyst_research_sources": list(doc.sources_used),
        "document_context_available": True,
        "quartr_summary_available": doc.is_manual_override,
        "management_tone_label": doc.management_tone_label,
        "earnings_quality_label": doc.earnings_quality_label,
        "guidance_comment": doc.guidance_comment or record.get("guidance_comment"),
        "revenue_comment": doc.revenue_comment,
        "margin_comment": doc.margin_comment,
        "key_risks": doc.key_risks or record.get("key_risks"),
        "key_opportunities": doc.key_opportunities,
        "analyst_questions_summary": doc.analyst_questions_summary,
        "quartr_bullish_points": doc.bullish_points or None,
        "quartr_bearish_points": doc.bearish_points or None,
        "quartr_research_summary": doc.research_summary,
        "quartr_quarter": doc.quarter,
        "quartr_earnings_date": doc.earnings_date or record.get("last_earnings_date"),
        "last_earnings_date": doc.earnings_date or record.get("last_earnings_date"),
        "quartr_transcript_confidence": doc.transcript_confidence,
        "quartr_source": doc.source,
        "earnings_intelligence_document": doc.to_dict(),
        "data_integrations": integrations,
    }
    if doc.primary_news_headline:
        result["news_headline"] = doc.primary_news_headline
        result["top_news_title"] = doc.primary_news_headline
    return result


def format_earnings_intelligence_console(ticker: str) -> str:
    doc = build_earnings_document(ticker, use_cache=False)
    if not doc.available:
        return (
            f"No Earnings Intelligence for {ticker.upper()}. "
            "Run: python main.py earnings-intelligence-run --tickers "
            f"{ticker.upper()} --safe"
        )
    lines = [
        f"Earnings Intelligence — {doc.ticker} ({doc.source})",
        f"  Confidence: {doc.confidence} | Transcript confidence: {doc.transcript_confidence}",
        f"  Quarter: {doc.quarter or 'n/a'} | Earnings date: {doc.earnings_date or 'n/a'}",
        f"  Tone: {doc.management_tone_label} | Quality: {doc.earnings_quality_label}",
        f"  Sources: {', '.join(doc.sources_used) or 'none'}",
        f"  Summary: {doc.research_summary}",
    ]
    if doc.revenue_comment:
        lines.append(f"  Revenue: {doc.revenue_comment}")
    if doc.margin_comment:
        lines.append(f"  Margin: {doc.margin_comment}")
    if doc.guidance_comment:
        lines.append(f"  Guidance: {doc.guidance_comment[:160]}")
    if doc.bullish_points:
        lines.append(f"  Bullish: {doc.bullish_points}")
    if doc.bearish_points:
        lines.append(f"  Bearish: {doc.bearish_points}")
    if doc.analyst_questions_summary:
        lines.append(f"  Analyst themes: {doc.analyst_questions_summary[:160]}")
    if doc.key_risks:
        lines.append(f"  Risks: {doc.key_risks[:160]}")
    return "\n".join(lines)


def _empty_payload(record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    integrations = dict((record or {}).get("data_integrations") or {})
    integrations["earnings_intelligence"] = "missing"
    integrations["catalyst_research"] = "missing"
    integrations["quartr_research"] = "missing"
    return {
        "earnings_intelligence_available": False,
        "catalyst_research_available": False,
        "catalyst_research_source": None,
        "catalyst_research_confidence": CONFIDENCE_LOW,
        "document_context_available": False,
        "quartr_summary_available": False,
        "quartr_research_summary": None,
        "data_integrations": integrations,
    }


def _etf_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    integrations = dict(record.get("data_integrations") or {})
    integrations["earnings_intelligence"] = "etf_not_applicable"
    integrations["catalyst_research"] = "etf_not_applicable"
    integrations["quartr_research"] = integrations.get("quartr_research") or "missing"
    return {
        "earnings_intelligence_available": False,
        "catalyst_research_available": False,
        "catalyst_research_source": "etf_not_applicable",
        "catalyst_research_summary": "ETF — earnings intelligence not applicable",
        "document_context_available": False,
        "quartr_summary_available": False,
        "data_integrations": integrations,
    }
