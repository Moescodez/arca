"""
Catalyst Research Engine — unified automated document/catalyst intelligence.

Merges SEC EDGAR, Finnhub earnings/EPS, company news, and Alpha Vantage fundamentals.
Manual Quartr CSV import remains an optional high-confidence override.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from configs.catalyst_research import (
    CATALYST_RESEARCH_CACHE_DIR,
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    ENGINE_RESULT_TTL,
    FINNHUB_NEWS_TTL,
    MIN_NEWS_HEADLINES,
    SOURCE_ALPHA_VANTAGE,
    SOURCE_FINNHUB,
    SOURCE_FINNHUB_NEWS,
    SOURCE_MERGED,
    SOURCE_QUARTR_MANUAL,
    SOURCE_SEC_EDGAR,
)
from configs.quartr_research import SOURCE_QUARTR_MANUAL as QUARTR_MANUAL_TAG
from src.strategy.company_evaluation import is_etf_instrument

logger = logging.getLogger(__name__)

_engine_cache: Dict[str, Dict[str, Any]] = {}


def clear_catalyst_research_cache() -> None:
    _engine_cache.clear()


def is_document_context_available(record: Dict[str, Any]) -> bool:
    """True when manual override, Earnings Intelligence, SEC, or legacy catalyst research is present."""
    if record.get("document_context_available"):
        return True
    if record.get("earnings_intelligence_available"):
        return True
    tv = record.get("tv_equivalent_enrichment") or {}
    if tv.get("catalyst_context") or record.get("tradingview_equivalent_connected"):
        return True
    return bool(
        record.get("quartr_summary_available")
        or record.get("sec_filings_available")
        or record.get("catalyst_research_available")
    )


def enrich_catalyst_research(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Attach unified catalyst research fields to a scan record.

    Delegates to Earnings Intelligence (automated Quartr replacement).
    Manual Quartr CSV override still wins inside that engine.
    """
    from src.earnings_intelligence.engine import enrich_earnings_intelligence

    return enrich_earnings_intelligence(record)


def _load_manual_quartr_override(ticker: str) -> Optional[Dict[str, Any]]:
    try:
        from src.strategy.quartr_research import get_latest_quartr_note

        return get_latest_quartr_note(ticker)
    except Exception as exc:
        logger.debug("Manual Quartr load failed for %s: %s", ticker, exc)
        return None


def _apply_manual_override(record: Dict[str, Any], note: Dict[str, Any]) -> Dict[str, Any]:
    bullish = note.get("bullish_points") or ""
    bearish = note.get("bearish_points") or ""
    integrations = dict(record.get("data_integrations") or {})
    integrations["quartr_research"] = "available"
    integrations["catalyst_research"] = "available"

    updates: Dict[str, Any] = {
        "catalyst_research_available": True,
        "catalyst_research_source": SOURCE_QUARTR_MANUAL,
        "catalyst_research_confidence": CONFIDENCE_HIGH,
        "document_context_available": True,
        "quartr_summary_available": True,
        "management_tone_label": note.get("management_tone_label", "Unknown"),
        "earnings_quality_label": note.get("earnings_quality_label", "Unknown"),
        "quartr_bullish_points": bullish,
        "quartr_bearish_points": bearish,
        "quartr_research_summary": note.get("quartr_research_summary") or _build_note_summary(note),
        "quartr_quarter": note.get("quarter"),
        "quartr_earnings_date": note.get("earnings_date"),
        "quartr_transcript_confidence": note.get("transcript_confidence"),
        "quartr_source": QUARTR_MANUAL_TAG,
        "guidance_comment": note.get("guidance_comment") or record.get("guidance_comment"),
        "revenue_comment": note.get("revenue_comment"),
        "margin_comment": note.get("margin_comment"),
        "key_risks": note.get("key_risks") or record.get("key_risks"),
        "key_opportunities": note.get("key_opportunities"),
        "analyst_questions_summary": note.get("analyst_questions_summary"),
        "catalyst_research_summary": note.get("quartr_research_summary") or _build_note_summary(note),
        "catalyst_research_attribution": "Manual Quartr CSV override (high confidence)",
        "data_integrations": integrations,
    }
    return updates


def _build_automated_research(ticker: str, record: Dict[str, Any]) -> Dict[str, Any]:
    cached = _read_engine_cache(ticker)
    if cached:
        return cached

    sources_used: List[str] = []
    bullish_parts: List[str] = []
    bearish_parts: List[str] = []
    summary_parts: List[str] = []
    guidance = ""
    tone = "Unknown"
    quality = "Unknown"
    key_risks = ""
    news_headlines: List[str] = []

    # SEC EDGAR — prefer fields already on record from enrich_sec_document_context
    if record.get("sec_filings_available"):
        sources_used.append(SOURCE_SEC_EDGAR)
        sec_summary = record.get("sec_document_summary") or ""
        if sec_summary:
            summary_parts.append(sec_summary[:200])
        sec_guidance = record.get("guidance_comment") or ""
        if sec_guidance:
            guidance = sec_guidance
            summary_parts.append(sec_guidance)
        sec_tone = record.get("management_tone_label")
        if sec_tone and sec_tone != "Unknown":
            tone = sec_tone
        sec_quality = record.get("earnings_quality_label")
        if sec_quality and sec_quality != "Unknown":
            quality = sec_quality
        sec_risks = record.get("key_risks") or ""
        if sec_risks:
            key_risks = sec_risks
            bearish_parts.append(sec_risks[:160])
        if record.get("sec_latest_8k_description"):
            summary_parts.append(str(record["sec_latest_8k_description"])[:120])
    else:
        sec_ctx = _fetch_sec_context(ticker)
        if sec_ctx.get("available"):
            sources_used.append(SOURCE_SEC_EDGAR)
            if sec_ctx.get("document_summary"):
                summary_parts.append(sec_ctx["document_summary"][:200])
            if sec_ctx.get("guidance_comment"):
                guidance = sec_ctx["guidance_comment"]
            if sec_ctx.get("management_tone_label", "Unknown") != "Unknown":
                tone = sec_ctx["management_tone_label"]
            if sec_ctx.get("earnings_quality_label", "Unknown") != "Unknown":
                quality = sec_ctx["earnings_quality_label"]
            if sec_ctx.get("key_risks"):
                key_risks = sec_ctx["key_risks"]
                bearish_parts.append(sec_ctx["key_risks"][:160])

    # Finnhub EPS surprise — from catalyst_intelligence fields on record
    if record.get("finnhub_eps_available"):
        sources_used.append(SOURCE_FINNHUB)
        eps_label = record.get("eps_surprise_label") or ""
        surprise = record.get("eps_surprise_pct")
        period = record.get("eps_report_period") or ""
        eps_line = f"EPS surprise: {eps_label}"
        if surprise is not None:
            eps_line += f" ({surprise:+.1f}%)"
        if period:
            eps_line += f" [{period}]"
        summary_parts.append(eps_line)
        tone, quality = _merge_eps_signals(tone, quality, eps_label, surprise)
        if eps_label in ("Strong Positive Surprise", "Weak Positive Surprise"):
            bullish_parts.append(eps_line)
        elif eps_label in ("Negative Surprise", "Slight Miss"):
            bearish_parts.append(eps_line)

    # Finnhub company news
    news_ctx = _fetch_finnhub_news_context(ticker)
    if news_ctx.get("available"):
        sources_used.append(SOURCE_FINNHUB_NEWS)
        news_headlines = news_ctx.get("headlines") or []
        sentiment = news_ctx.get("sentiment_label") or "neutral"
        if news_headlines:
            summary_parts.append(f"News ({len(news_headlines)} headlines, {sentiment} tone)")
            record_headline = news_headlines[0]
            if sentiment == "positive":
                bullish_parts.append(record_headline[:120])
            elif sentiment == "negative":
                bearish_parts.append(record_headline[:120])
            else:
                summary_parts.append(record_headline[:100])

    # Alpha Vantage fundamentals from company evaluation snapshot
    av_ctx = _alpha_vantage_context(record)
    if av_ctx.get("available"):
        sources_used.append(SOURCE_ALPHA_VANTAGE)
        av_summary = av_ctx.get("summary") or ""
        if av_summary:
            summary_parts.append(av_summary)
        rev_growth = av_ctx.get("revenue_growth")
        earn_growth = av_ctx.get("earnings_growth")
        if rev_growth is not None and rev_growth >= 0.10:
            bullish_parts.append(f"Revenue growth {rev_growth * 100:.0f}% (Alpha Vantage)")
        elif rev_growth is not None and rev_growth < 0:
            bearish_parts.append(f"Revenue decline {rev_growth * 100:.0f}% (Alpha Vantage)")
        if earn_growth is not None and earn_growth >= 0.15:
            bullish_parts.append(f"Earnings growth {earn_growth * 100:.0f}% (Alpha Vantage)")
        elif earn_growth is not None and earn_growth < 0:
            bearish_parts.append(f"Earnings decline {earn_growth * 100:.0f}% (Alpha Vantage)")
        if quality == "Unknown":
            quality = _quality_from_fundamentals(rev_growth, earn_growth)

    # Catalyst intelligence summary (price reaction context)
    cat_summary = record.get("catalyst_summary") or ""
    if cat_summary and record.get("catalyst_earnings_source") not in (None, "missing"):
        summary_parts.append(cat_summary[:160])

    confidence = _compute_confidence(sources_used, tone, quality, bullish_parts, bearish_parts)
    research_summary = _build_merged_summary(ticker, sources_used, summary_parts)
    attribution = _build_attribution(sources_used)

    result = {
        "available": bool(sources_used),
        "sources": sources_used,
        "confidence": confidence,
        "management_tone_label": tone,
        "earnings_quality_label": quality,
        "guidance_comment": guidance,
        "key_risks": key_risks,
        "bullish_points": "; ".join(bullish_parts) if bullish_parts else "",
        "bearish_points": "; ".join(bearish_parts) if bearish_parts else "",
        "research_summary": research_summary,
        "attribution": attribution,
        "news_headlines": news_headlines[:5],
        "news_headline": news_headlines[0] if news_headlines else None,
    }
    _write_engine_cache(ticker, result)
    return result


def _apply_automated_research(record: Dict[str, Any], automated: Dict[str, Any]) -> Dict[str, Any]:
    integrations = dict(record.get("data_integrations") or {})
    integrations["quartr_research"] = integrations.get("quartr_research") or "missing"

    if not automated.get("available"):
        integrations["catalyst_research"] = "missing"
        return {
            "catalyst_research_available": False,
            "catalyst_research_source": None,
            "catalyst_research_confidence": CONFIDENCE_LOW,
            "document_context_available": bool(record.get("sec_filings_available")),
            "quartr_summary_available": False,
            "management_tone_label": record.get("management_tone_label"),
            "earnings_quality_label": record.get("earnings_quality_label"),
            "quartr_bullish_points": None,
            "quartr_bearish_points": None,
            "quartr_research_summary": None,
            "quartr_quarter": None,
            "quartr_earnings_date": record.get("last_earnings_date"),
            "quartr_transcript_confidence": None,
            "quartr_source": None,
            "catalyst_research_summary": None,
            "catalyst_research_attribution": "No automated catalyst research sources available",
            "data_integrations": integrations,
        }

    integrations["catalyst_research"] = "available"
    source_label = SOURCE_MERGED if len(automated.get("sources") or []) > 1 else (
        (automated.get("sources") or [SOURCE_MERGED])[0]
    )

    updates: Dict[str, Any] = {
        "catalyst_research_available": True,
        "catalyst_research_source": source_label,
        "catalyst_research_confidence": automated.get("confidence", CONFIDENCE_LOW),
        "document_context_available": True,
        "quartr_summary_available": False,
        "management_tone_label": automated.get("management_tone_label", "Unknown"),
        "earnings_quality_label": automated.get("earnings_quality_label", "Unknown"),
        "quartr_bullish_points": automated.get("bullish_points") or None,
        "quartr_bearish_points": automated.get("bearish_points") or None,
        "quartr_research_summary": automated.get("research_summary"),
        "quartr_quarter": None,
        "quartr_earnings_date": record.get("last_earnings_date"),
        "quartr_transcript_confidence": automated.get("confidence"),
        "quartr_source": "catalyst_research_engine",
        "guidance_comment": automated.get("guidance_comment") or record.get("guidance_comment"),
        "key_risks": automated.get("key_risks") or record.get("key_risks"),
        "catalyst_research_summary": automated.get("research_summary"),
        "catalyst_research_attribution": automated.get("attribution"),
        "catalyst_research_sources": automated.get("sources") or [],
        "data_integrations": integrations,
    }
    if automated.get("news_headline") and not record.get("news_headline"):
        updates["news_headline"] = automated["news_headline"]
    if automated.get("news_headlines") and not record.get("top_news_title"):
        headlines = automated["news_headlines"]
        if headlines:
            updates["top_news_title"] = headlines[0]
    return updates


def _fetch_sec_context(ticker: str) -> Dict[str, Any]:
    try:
        from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_context

        ctx = fetch_sec_filing_context(ticker, include_excerpt=True)
        return ctx.to_dict()
    except Exception as exc:
        logger.debug("SEC context fetch failed for %s: %s", ticker, exc)
        return {"available": False}


def _fetch_finnhub_news_context(ticker: str) -> Dict[str, Any]:
    cache_path = CATALYST_RESEARCH_CACHE_DIR / f"{ticker.upper()}_news.json"
    cached = _read_json_cache(cache_path, FINNHUB_NEWS_TTL)
    if cached is not None:
        return cached

    result: Dict[str, Any] = {"available": False, "headlines": [], "sentiment_label": "neutral"}
    try:
        from src.config.settings import FINNHUB_API_KEY

        if not (FINNHUB_API_KEY or "").strip():
            return result

        from datetime import date

        end = date.today()
        start = end - timedelta(days=14)
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        articles = FinnhubDataFetcher().get_company_news(ticker, start.isoformat(), end.isoformat())
        if not articles or len(articles) < MIN_NEWS_HEADLINES:
            return result

        headlines = [str(a.get("headline") or "").strip() for a in articles[:8] if a.get("headline")]
        if not headlines:
            return result

        pos = sum(1 for h in headlines if _headline_sentiment(h) == "positive")
        neg = sum(1 for h in headlines if _headline_sentiment(h) == "negative")
        if pos > neg:
            sentiment = "positive"
        elif neg > pos:
            sentiment = "negative"
        else:
            sentiment = "neutral"

        result = {
            "available": True,
            "headlines": headlines,
            "sentiment_label": sentiment,
            "article_count": len(articles),
        }
        _write_json_cache(cache_path, result)
    except Exception as exc:
        logger.debug("Finnhub news context failed for %s: %s", ticker, exc)
    return result


def _alpha_vantage_context(record: Dict[str, Any]) -> Dict[str, Any]:
    snap = record.get("fundamentals_snapshot") or {}
    sources = snap.get("fundamentals_sources") or []
    if "alpha_vantage" not in sources and snap.get("source") != "alpha_vantage":
        av_fields = {
            k: record.get(k)
            for k in ("revenue_growth", "earnings_growth", "profit_margin", "short_name")
            if record.get(k) is not None
        }
        if not av_fields:
            return {"available": False}
        snap = av_fields

    rev = snap.get("revenue_growth")
    earn = snap.get("earnings_growth")
    margin = snap.get("profit_margin")
    name = snap.get("short_name") or record.get("ticker") or ""
    parts = []
    if rev is not None:
        parts.append(f"revenue growth {float(rev) * 100:.0f}%")
    if earn is not None:
        parts.append(f"earnings growth {float(earn) * 100:.0f}%")
    if margin is not None:
        parts.append(f"margin {float(margin) * 100:.1f}%")
    summary = f"{name}: " + ", ".join(parts) if parts else ""
    return {
        "available": bool(parts),
        "revenue_growth": _safe_float(rev),
        "earnings_growth": _safe_float(earn),
        "profit_margin": _safe_float(margin),
        "summary": summary,
    }


def _merge_eps_signals(
    tone: str,
    quality: str,
    eps_label: str,
    surprise: Any,
) -> Tuple[str, str]:
    new_tone = tone
    new_quality = quality
    if eps_label == "Strong Positive Surprise":
        new_tone = "Bullish" if tone == "Unknown" else tone
        new_quality = "Strong" if quality == "Unknown" else quality
    elif eps_label == "Weak Positive Surprise":
        new_tone = "Neutral" if tone == "Unknown" else tone
        new_quality = "Mixed" if quality == "Unknown" else quality
    elif eps_label == "Negative Surprise":
        new_tone = "Concerning" if tone == "Unknown" else tone
        new_quality = "Weak" if quality == "Unknown" else quality
    elif eps_label == "Slight Miss" and quality == "Unknown":
        new_quality = "Mixed"
    elif surprise is not None:
        try:
            sp = float(surprise)
            if sp >= 5 and quality == "Unknown":
                new_quality = "Strong"
            elif sp <= -5 and quality == "Unknown":
                new_quality = "Weak"
        except (TypeError, ValueError):
            pass
    return new_tone, new_quality


def _quality_from_fundamentals(
    rev_growth: Optional[float],
    earn_growth: Optional[float],
) -> str:
    if rev_growth is not None and earn_growth is not None:
        if rev_growth >= 0.08 and earn_growth >= 0.10:
            return "Strong"
        if rev_growth < 0 or earn_growth < -0.05:
            return "Weak"
        return "Mixed"
    if rev_growth is not None:
        return "Strong" if rev_growth >= 0.10 else ("Weak" if rev_growth < 0 else "Mixed")
    return "Unknown"


def _compute_confidence(
    sources: List[str],
    tone: str,
    quality: str,
    bullish: List[str],
    bearish: List[str],
) -> str:
    if SOURCE_SEC_EDGAR in sources and SOURCE_FINNHUB in sources:
        return CONFIDENCE_HIGH
    if SOURCE_SEC_EDGAR in sources or (SOURCE_FINNHUB in sources and (bullish or bearish)):
        return CONFIDENCE_MEDIUM
    if len(sources) >= 2 and (tone != "Unknown" or quality != "Unknown"):
        return CONFIDENCE_MEDIUM
    if sources:
        return CONFIDENCE_LOW
    return CONFIDENCE_LOW


def _build_merged_summary(ticker: str, sources: List[str], parts: List[str]) -> str:
    if not parts:
        return f"Catalyst Research ({ticker}): automated context from {', '.join(sources) or 'no sources'}."
    text = ". ".join(p for p in parts if p)
    prefix = f"Catalyst Research — {ticker}: "
    body = text[:300 - len(prefix)]
    return prefix + body + ("…" if len(text) > len(body) else "")


def _build_attribution(sources: List[str]) -> str:
    labels = {
        SOURCE_SEC_EDGAR: "SEC EDGAR filings",
        SOURCE_FINNHUB: "Finnhub EPS/earnings",
        SOURCE_FINNHUB_NEWS: "Finnhub company news",
        SOURCE_ALPHA_VANTAGE: "Alpha Vantage fundamentals",
    }
    named = [labels.get(s, s) for s in sources]
    if not named:
        return "Catalyst Research: no sources"
    return "Catalyst Research: " + ", ".join(named)


def _build_note_summary(note: Dict[str, Any]) -> str:
    parts = []
    if note.get("quarter"):
        parts.append(str(note["quarter"]))
    for key in ("revenue_comment", "margin_comment", "guidance_comment"):
        if note.get(key):
            parts.append(str(note[key]))
    if note.get("management_tone"):
        parts.append(f"Tone: {note['management_tone']}")
    if not parts:
        return "Manual research note on file — see bullish/bearish points."
    text = ". ".join(parts)
    return text[:320] + ("…" if len(text) > 320 else "")


def _headline_sentiment(headline: str) -> str:
    lower = headline.lower()
    neg = ("miss", "cut", "downgrade", "lawsuit", "decline", "weak", "loss", "probe")
    pos = ("beat", "raise", "upgrade", "surge", "record", "strong", "growth", "profit")
    if any(w in lower for w in neg):
        return "negative"
    if any(w in lower for w in pos):
        return "positive"
    return "neutral"


def _etf_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    integrations = dict(record.get("data_integrations") or {})
    integrations["catalyst_research"] = "etf_not_applicable"
    integrations["quartr_research"] = integrations.get("quartr_research") or "missing"
    return {
        "catalyst_research_available": False,
        "catalyst_research_source": "etf_not_applicable",
        "catalyst_research_confidence": CONFIDENCE_LOW,
        "document_context_available": False,
        "quartr_summary_available": False,
        "catalyst_research_summary": "ETF — catalyst document research not applicable",
        "catalyst_research_attribution": "ETF instrument",
        "data_integrations": integrations,
    }


def _missing_fields(record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    integrations = dict((record or {}).get("data_integrations") or {})
    integrations["catalyst_research"] = "missing"
    integrations["quartr_research"] = integrations.get("quartr_research") or "missing"
    return {
        "catalyst_research_available": False,
        "catalyst_research_source": None,
        "catalyst_research_confidence": CONFIDENCE_LOW,
        "document_context_available": False,
        "quartr_summary_available": False,
        "management_tone_label": None,
        "earnings_quality_label": None,
        "quartr_bullish_points": None,
        "quartr_bearish_points": None,
        "quartr_research_summary": None,
        "quartr_quarter": None,
        "quartr_earnings_date": None,
        "quartr_transcript_confidence": None,
        "quartr_source": None,
        "catalyst_research_summary": None,
        "catalyst_research_attribution": None,
        "data_integrations": integrations,
    }


def _read_engine_cache(ticker: str) -> Optional[Dict[str, Any]]:
    sym = ticker.upper()
    if sym in _engine_cache:
        entry = _engine_cache[sym]
        if time.time() - entry.get("_ts", 0) < ENGINE_RESULT_TTL:
            return {k: v for k, v in entry.items() if k != "_ts"}
    path = CATALYST_RESEARCH_CACHE_DIR / f"{sym}.json"
    cached = _read_json_cache(path, ENGINE_RESULT_TTL)
    if cached:
        _engine_cache[sym] = {**cached, "_ts": time.time()}
        return cached
    return None


def _write_engine_cache(ticker: str, payload: Dict[str, Any]) -> None:
    sym = ticker.upper()
    _engine_cache[sym] = {**payload, "_ts": time.time()}
    _write_json_cache(CATALYST_RESEARCH_CACHE_DIR / f"{sym}.json", payload)


def _read_json_cache(path: Path, ttl_sec: int) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        if time.time() - path.stat().st_mtime > ttl_sec:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json_cache(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug("Cache write failed %s: %s", path, exc)


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        val = float(value)
        if val != val:
            return None
        return val
    except (TypeError, ValueError):
        return None


def catalyst_research_watchlist_bonus(record: Dict[str, Any]) -> float:
    """Small nudge from catalyst research — does not override gates."""
    if not is_document_context_available(record):
        return 0.0
    quality = record.get("earnings_quality_label") or "Unknown"
    tone = record.get("management_tone_label") or "Unknown"
    bonus = 0.0
    conf = record.get("catalyst_research_confidence") or CONFIDENCE_LOW
    if quality == "Strong":
        bonus += 5.0
    elif quality == "Mixed":
        bonus += 2.0
    elif quality == "Weak":
        bonus -= 6.0
    if tone == "Concerning":
        bonus -= 4.0
    elif tone == "Bullish" and quality == "Strong":
        bonus += 2.0
    if conf == CONFIDENCE_HIGH:
        bonus += 1.0
    elif conf == CONFIDENCE_LOW and record.get("catalyst_research_available"):
        bonus -= 1.0
    return bonus


def format_catalyst_research_console_line(record: Dict[str, Any]) -> str:
    if not record.get("catalyst_research_available") and not record.get("quartr_summary_available"):
        return ""
    tone = record.get("management_tone_label", "Unknown")
    quality = record.get("earnings_quality_label", "Unknown")
    summary = record.get("catalyst_research_summary") or record.get("quartr_research_summary") or ""
    short = summary[:85] + "…" if len(summary) > 85 else summary
    ticker = record.get("ticker") or "?"
    source = record.get("catalyst_research_source") or "manual"
    conf = record.get("catalyst_research_confidence") or "?"
    return f"      {ticker} | Catalyst Research ({source}/{conf}): {tone} / {quality} — {short}"


def format_catalyst_research_summary_console(ticker: str) -> str:
    """CLI-friendly summary for one ticker."""
    from src.strategy.quartr_research import get_latest_quartr_note

    sym = ticker.upper().strip()
    manual = get_latest_quartr_note(sym)
    if manual:
        lines = [
            f"Catalyst Research — {manual.get('ticker')} (manual Quartr override)",
            f"  Earnings date: {manual.get('earnings_date') or 'n/a'}",
            f"  Tone: {manual.get('management_tone_label')} | Quality: {manual.get('earnings_quality_label')}",
            f"  Summary: {manual.get('quartr_research_summary', '')}",
        ]
        if manual.get("bullish_points"):
            lines.append(f"  Bullish: {manual.get('bullish_points')}")
        if manual.get("bearish_points"):
            lines.append(f"  Bearish: {manual.get('bearish_points')}")
        return "\n".join(lines)

    record: Dict[str, Any] = {"ticker": sym}
    from src.strategy.catalyst_intelligence import enrich_catalyst_intelligence
    from src.strategy.sec_catalyst_enrichment import enrich_sec_document_context

    record.update(enrich_catalyst_intelligence(record))
    record.update(enrich_sec_document_context(record))
    record.update(enrich_catalyst_research(record))

    if not record.get("catalyst_research_available"):
        return (
            f"No Catalyst Research for {sym}. "
            "Sources: SEC EDGAR, Finnhub EPS/news, Alpha Vantage. "
            "Optional override: python main.py import-quartr-notes <csv>"
        )

    lines = [
        f"Catalyst Research — {sym} ({record.get('catalyst_research_source')})",
        f"  Confidence: {record.get('catalyst_research_confidence')}",
        f"  Attribution: {record.get('catalyst_research_attribution')}",
        f"  Tone: {record.get('management_tone_label')} | Quality: {record.get('earnings_quality_label')}",
        f"  Summary: {record.get('catalyst_research_summary', '')}",
    ]
    sources = record.get("catalyst_research_sources") or []
    if sources:
        lines.append(f"  Sources merged: {', '.join(sources)}")
    if record.get("quartr_bullish_points"):
        lines.append(f"  Bullish: {record.get('quartr_bullish_points')}")
    if record.get("quartr_bearish_points"):
        lines.append(f"  Bearish: {record.get('quartr_bearish_points')}")
    if record.get("guidance_comment"):
        lines.append(f"  Guidance: {record.get('guidance_comment')}")
    return "\n".join(lines)
