"""
SEC EDGAR document context — direct filing enrichment (Quartr alternative).
"""

from __future__ import annotations

from typing import Any, Dict

from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_context
from src.strategy.company_evaluation import is_etf_instrument


def enrich_sec_document_context(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Attach SEC filing metadata and optional 8-K excerpt.

    Does not override manual Quartr notes. When Quartr is missing, fills
    guidance/tone/quality fields from SEC text heuristics (real data only).
    """
    ticker = str(record.get("ticker") or "").upper().strip()
    if not ticker or is_etf_instrument(ticker, record):
        return _missing_sec_fields(record)

    ctx = fetch_sec_filing_context(ticker, include_excerpt=True)
    integrations = dict(record.get("data_integrations") or {})
    if not ctx.available:
        integrations["sec_edgar"] = "missing"
        return {
            "sec_filings_available": False,
            "sec_filing_context": ctx.to_dict(),
            "data_integrations": integrations,
        }

    integrations["sec_edgar"] = "available"
    updates: Dict[str, Any] = {
        "sec_filings_available": True,
        "sec_cik": ctx.cik,
        "sec_company_name": ctx.company_name,
        "sec_latest_10k_date": ctx.latest_10k_date,
        "sec_latest_10q_date": ctx.latest_10q_date,
        "sec_latest_8k_date": ctx.latest_8k_date,
        "sec_latest_8k_description": ctx.latest_8k_description,
        "sec_document_summary": ctx.document_summary,
        "sec_source": "sec_edgar",
        "sec_filing_context": ctx.to_dict(),
        "data_integrations": integrations,
    }

    doc_on_file = bool(
        record.get("document_context_available")
        or record.get("quartr_summary_available")
        or record.get("catalyst_research_available")
    )
    if not doc_on_file and ctx.document_excerpt:
        if ctx.guidance_comment and not record.get("guidance_comment"):
            updates["guidance_comment"] = ctx.guidance_comment
        if ctx.management_tone_label != "Unknown":
            updates["management_tone_label"] = ctx.management_tone_label
        if ctx.earnings_quality_label != "Unknown":
            updates["earnings_quality_label"] = ctx.earnings_quality_label
        if ctx.key_risks and not record.get("key_risks"):
            updates["key_risks"] = ctx.key_risks
        updates["sec_catalyst_fallback"] = True

    return updates


def _missing_sec_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    integrations = dict(record.get("data_integrations") or {})
    integrations["sec_edgar"] = "missing"
    return {
        "sec_filings_available": False,
        "sec_catalyst_fallback": False,
        "data_integrations": integrations,
    }
