"""Merge provider payloads into a full Quartr-shaped EarningsDocument."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from configs.earnings_intelligence import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    SOURCE_EARNINGS_INTEL,
    SOURCE_FINNHUB,
    SOURCE_SEC,
)
from configs.quartr_research import SOURCE_QUARTR_MANUAL
from src.earnings_intelligence.heuristics import (
    build_analyst_questions_summary,
    build_bullish_bearish_points,
    build_margin_comment,
    build_research_summary,
    build_revenue_comment,
    classify_quality,
    classify_tone,
    compute_transcript_confidence,
    extract_guidance_snippet,
    fiscal_quarter_from_date,
    merge_quality,
    merge_tone,
)
from src.earnings_intelligence.models import EarningsDocument
from src.earnings_intelligence.providers.finnhub import fetch_finnhub_earnings, fetch_finnhub_news
from src.earnings_intelligence.providers.fundamentals import fetch_fundamentals_context
from src.earnings_intelligence.providers.manual import fetch_manual_note
from src.earnings_intelligence.providers.sec import fetch_sec_context


def _doc_from_manual(note: Dict[str, Any]) -> EarningsDocument:
    return EarningsDocument(
        ticker=str(note.get("ticker") or "").upper(),
        quarter=note.get("quarter"),
        earnings_date=note.get("earnings_date"),
        revenue_comment=str(note.get("revenue_comment") or ""),
        margin_comment=str(note.get("margin_comment") or ""),
        guidance_comment=str(note.get("guidance_comment") or ""),
        management_tone=str(note.get("management_tone") or ""),
        management_tone_label=str(note.get("management_tone_label") or "Unknown"),
        earnings_quality_label=str(note.get("earnings_quality_label") or "Unknown"),
        key_risks=str(note.get("key_risks") or ""),
        key_opportunities=str(note.get("key_opportunities") or ""),
        analyst_questions_summary=str(note.get("analyst_questions_summary") or ""),
        bullish_points=str(note.get("bullish_points") or ""),
        bearish_points=str(note.get("bearish_points") or ""),
        transcript_confidence=str(note.get("transcript_confidence") or "high"),
        research_summary=str(note.get("quartr_research_summary") or note.get("research_summary") or ""),
        source=SOURCE_QUARTR_MANUAL,
        sources_used=[SOURCE_QUARTR_MANUAL],
        confidence=CONFIDENCE_HIGH,
        available=True,
        is_manual_override=True,
        fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    )


def merge_earnings_document(ticker: str, record: Optional[Dict[str, Any]] = None) -> EarningsDocument:
    """Build automated Quartr-equivalent document from all providers."""
    sym = ticker.upper().strip()
    manual = fetch_manual_note(sym)
    if manual:
        return _doc_from_manual(manual)

    sec = fetch_sec_context(sym)
    fh = fetch_finnhub_earnings(sym)
    news = fetch_finnhub_news(sym)
    fund = fetch_fundamentals_context(sym, record)

    sources: List[str] = []
    provenance: Dict[str, str] = {}
    sec_excerpt = str(sec.get("document_excerpt") or sec.get("document_summary") or "")

    if sec.get("available"):
        sources.append(SOURCE_SEC)
    if fh.get("available"):
        sources.append(SOURCE_FINNHUB)
    if news.get("available"):
        sources.append("finnhub_news")
    if fund.get("available"):
        sources.append("alpha_vantage")

    headlines = list(news.get("headlines") or [])
    earnings_date = fh.get("last_earnings_date") or sec.get("latest_8k_date")
    if record:
        earnings_date = earnings_date or record.get("last_earnings_date")

    quarter = fiscal_quarter_from_date(earnings_date)
    eps_label = fh.get("eps_surprise_label")
    eps_surprise = fh.get("eps_surprise_pct")

    revenue_comment = build_revenue_comment(
        eps_label=eps_label,
        eps_surprise=eps_surprise,
        revenue_growth=fund.get("revenue_growth"),
        sec_excerpt=sec_excerpt,
        headlines=headlines,
    )
    if revenue_comment:
        provenance["revenue_comment"] = SOURCE_FINNHUB if eps_label else SOURCE_SEC

    margin_comment = build_margin_comment(
        operating_margin=fund.get("operating_margin"),
        gross_margin=fund.get("gross_margin"),
        sec_excerpt=sec_excerpt,
    )

    guidance_comment = str(sec.get("guidance_comment") or "")
    if not guidance_comment and sec_excerpt:
        guidance_comment = extract_guidance_snippet(sec_excerpt)
    if not guidance_comment and fund.get("analyst_rating_consensus"):
        guidance_comment = f"Analyst consensus: {fund.get('analyst_rating_consensus')}"
        if fund.get("forward_eps_estimate") is not None:
            guidance_comment += f"; forward EPS est. {fund.get('forward_eps_estimate')}"
    if not guidance_comment and eps_label and eps_label not in ("Missing Data", "No Clear Reaction"):
        guidance_comment = f"Earnings trajectory: {eps_label}"
        if fh.get("eps_surprise_pct") is not None:
            try:
                guidance_comment += f" ({float(fh['eps_surprise_pct']):+.1f}% vs est.)"
            except (TypeError, ValueError):
                pass

    tone_label = merge_tone(
        str(sec.get("management_tone_label") or "Unknown"),
        classify_tone(" ".join(headlines[:3])),
    )
    if eps_label in ("Strong Positive Surprise",):
        tone_label = merge_tone(tone_label, "Bullish")
    elif eps_label in ("Negative Surprise",):
        tone_label = merge_tone(tone_label, "Concerning")

    quality_label = merge_quality(
        str(sec.get("earnings_quality_label") or "Unknown"),
        classify_quality(sec_excerpt),
    )
    if eps_label in ("Strong Positive Surprise",):
        quality_label = merge_quality(quality_label, "Strong")
    elif eps_label in ("Negative Surprise", "Slight Miss"):
        quality_label = merge_quality(quality_label, "Weak")

    key_risks = str(sec.get("key_risks") or "")
    bearish_headlines = [h for h in headlines if "risk" in h.lower() or "concern" in h.lower()]
    if bearish_headlines and not key_risks:
        key_risks = bearish_headlines[0][:140]

    key_opportunities = ""
    opp_headlines = [h for h in headlines if any(w in h.lower() for w in ("beat", "raise", "record", "surge"))]
    if opp_headlines:
        key_opportunities = opp_headlines[0][:140]

    analyst_questions = build_analyst_questions_summary(headlines, key_risks)
    bull, bear = build_bullish_bearish_points(
        eps_label=eps_label,
        revenue_growth=fund.get("revenue_growth"),
        earnings_growth=fund.get("earnings_growth"),
        headlines=headlines,
        sec_excerpt=sec_excerpt,
        key_risks=key_risks,
        key_opportunities=key_opportunities,
    )

    transcript_conf = compute_transcript_confidence(sources, has_sec_excerpt=bool(sec_excerpt))
    summary_parts: List[str] = []
    if revenue_comment:
        summary_parts.append(revenue_comment)
    if guidance_comment:
        summary_parts.append(guidance_comment[:120])
    if headlines:
        summary_parts.append(f"News ({len(headlines)} headlines)")
    if eps_label and eps_label != "Missing Data":
        summary_parts.append(f"EPS {eps_label}")

    confidence = CONFIDENCE_LOW
    if SOURCE_SEC in sources and SOURCE_FINNHUB in sources:
        confidence = CONFIDENCE_HIGH
    elif len(sources) >= 2:
        confidence = CONFIDENCE_MEDIUM
    elif sources:
        confidence = CONFIDENCE_LOW

    available = bool(sources)
    return EarningsDocument(
        ticker=sym,
        quarter=quarter,
        earnings_date=earnings_date,
        revenue_comment=revenue_comment,
        margin_comment=margin_comment,
        guidance_comment=guidance_comment,
        management_tone="",
        management_tone_label=tone_label,
        earnings_quality_label=quality_label,
        key_risks=key_risks,
        key_opportunities=key_opportunities,
        analyst_questions_summary=analyst_questions,
        bullish_points=bull,
        bearish_points=bear,
        transcript_confidence=transcript_conf,
        research_summary=build_research_summary(sym, summary_parts),
        source=SOURCE_EARNINGS_INTEL,
        sources_used=sources,
        confidence=confidence,
        available=available,
        is_manual_override=False,
        field_provenance=provenance,
        primary_news_headline=headlines[0] if headlines else None,
        fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    )
