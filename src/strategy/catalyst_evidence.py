"""
Phase O2 — Catalyst / Quartr evidence table (13-category O1 blueprint explainability).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from configs.catalyst_intelligence import EARNINGS_RECENCY_DAYS
from configs.catalyst_quartr_blueprint import CATALYST_QUARTR_CATEGORY_KEYS, CATALYST_QUARTR_CATEGORY_WEIGHTS
from src.strategy import catalyst_quartr_analyst as cqa
from src.strategy.catalyst_research_engine import is_document_context_available


def _category_display(key: str) -> str:
    for cat in CATALYST_QUARTR_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return str(cat["name"])
    return key.replace("_", " ").title()


def _category_weight(key: str) -> int:
    for cat in CATALYST_QUARTR_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return int(cat["weight"])
    return 0


def _evidence_row(
    key: str,
    *,
    score: Optional[float],
    evidence: str,
    warning: str = "",
    missing: bool = False,
) -> Dict[str, Any]:
    return {
        "category": _category_display(key),
        "category_key": key,
        "score": score,
        "weight": _category_weight(key),
        "evidence": evidence,
        "missing_data": missing,
        "warning": warning or "",
    }


def _warn_low(score: Optional[float], extra: str = "") -> str:
    parts = []
    if score is not None and score < 50:
        parts.append("Below research threshold")
    if extra:
        parts.append(extra)
    return "; ".join(parts)


def _eval_earnings_date(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    last = record.get("last_earnings_date") or record.get("quartr_earnings_date")
    nxt = record.get("next_earnings_date")
    ticker = str(record.get("ticker") or "").upper()
    if not last and not nxt and ticker:
        try:
            from src.data.earnings_history.queries import get_last_earnings_date, get_next_earnings_date

            nxt = get_next_earnings_date(ticker, refresh_if_stale=False)
            last = get_last_earnings_date(ticker, refresh_if_stale=False)
        except Exception:
            pass
    if not last and not nxt:
        return None, "No earnings dates on file (Yahoo/Finnhub/TV-MIRROR1)", "Missing earnings date"
    score = cqa._score_earnings_date_context(record)
    parts = []
    if last:
        parts.append(f"Last earnings {last}")
    if nxt:
        parts.append(f"Next earnings {nxt}")
    ev = "; ".join(parts)
    if last:
        try:
            import pandas as pd

            dt = pd.to_datetime(last).date()
            days = (datetime.now().date() - dt).days
            ev += f" ({days}d since last report)"
            if days <= EARNINGS_RECENCY_DAYS:
                ev += " — within catalyst recency window"
        except Exception:
            pass
    elif nxt:
        ev += " — upcoming report scheduled (last report date not yet resolved)"
    return score, ev, _warn_low(score)


def _eval_earnings_reaction(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    label = record.get("earnings_reaction_label")
    if not label or label == "Missing Data":
        return None, "Earnings reaction not computed — need earnings date + OHLCV", "Missing earnings reaction"
    score = cqa._score_earnings_reaction(record)
    pct = record.get("price_change_after_earnings")
    ev = f"Reaction label: {label}"
    if pct is not None:
        ev += f" ({pct:+.1f}% post-event)"
    warn = "Negative earnings reaction" if label == "Negative Reaction" else _warn_low(score)
    return score, ev, warn


def _eval_guidance(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    tv = record.get("tv_equivalent_enrichment") or {}
    proxy = record.get("tv_guidance_proxy") or record.get("guidance_comment") or ""
    if not is_document_context_available(record):
        if tv.get("available") and proxy:
            score = cqa._score_guidance_quality(record)
            return score, f"TV-equivalent guidance proxy: {proxy[:120]}", _warn_low(score)
        return (
            None,
            "Catalyst Research missing — guidance not inferred",
            "Missing document context",
        )
    score = cqa._score_guidance_quality(record)
    summary = (
        (record.get("quartr_research_summary") or record.get("catalyst_research_summary") or proxy)[:120]
    )
    if record.get("tv_guidance_proxy") and not record.get("quartr_summary_available"):
        source = "tradingview_equivalent"
    else:
        source = record.get("catalyst_research_source") or record.get("quartr_source") or "catalyst_research"
    return score, f"Catalyst context ({source}): {summary or proxy or 'on file'}", _warn_low(score)


def _eval_management_tone(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    tone = record.get("management_tone_label")
    if not tone or tone == "Unknown":
        if not is_document_context_available(record):
            return None, "Management tone requires Catalyst Research context", "Missing document context"
        return 45.0, "Document context on file but tone label Unknown", "Tone not classified"
    score = cqa._score_management_tone(record)
    source = record.get("catalyst_research_attribution") or record.get("catalyst_research_source") or ""
    ev = f"Management tone: {tone}"
    if source:
        ev += f" ({source})"
    return score, ev, _warn_low(score, "Concerning tone" if tone == "Concerning" else "")


def _eval_analyst_questions(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    if not is_document_context_available(record):
        return None, "Analyst Q&A risk needs Catalyst Research context", "Missing document context"
    score = cqa._score_analyst_question_risk(record)
    risks = record.get("key_risks") or record.get("analyst_questions_summary") or ""
    ev = "Catalyst Research risk/Q&A fields reviewed" if risks else "No explicit analyst Q&A risks in context"
    return score, ev, _warn_low(score)


def _eval_quartr_notes(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    if not is_document_context_available(record):
        return None, "No bullish/bearish Catalyst Research points on file", "Missing document context"
    bull = (record.get("quartr_bullish_points") or "").strip()
    bear = (record.get("quartr_bearish_points") or "").strip()
    score = cqa._score_quartr_notes(record)
    ev = f"Bullish note length {len(bull)}; bearish note length {len(bear)}"
    return score, ev, _warn_low(score)


def _eval_news(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    sources = record.get("data_sources") or {}
    if str(sources.get("news", "")).lower() != "available":
        return None, "News feed not marked available", "Missing news catalyst"
    score = cqa._score_news_catalyst(record)
    headline = record.get("news_headline") or record.get("top_news_title")
    ev = f"News active; catalyst_type={record.get('catalyst_type', 'n/a')}"
    if headline:
        ev += f"; headline: {str(headline)[:80]}"
    return score, ev, _warn_low(score)


def _eval_sector(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    val = record.get("sector_aligned")
    if val is None:
        return None, "Sector alignment not determined", "Missing sector alignment"
    score = cqa._score_sector_alignment(record)
    return score, f"Sector aligned: {val}", _warn_low(score)


def _eval_market(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    val = record.get("market_aligned")
    if val is None:
        return None, "Market/macro alignment unclear", "Missing market alignment"
    score = cqa._score_market_alignment(record)
    macro = record.get("macro_context") or "neutral"
    return score, f"Market aligned: {val}; macro={macro}", _warn_low(score)


def _eval_volume(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    label = record.get("volume_confirmation")
    ratio = record.get("catalyst_volume_spike_ratio")
    if not label or label == "Missing":
        if ratio is None:
            return None, "Volume confirmation not computed", "Missing volume data"
    score = cqa._score_volume_confirmation(record)
    ev = f"Volume confirmation: {label or 'n/a'}"
    if ratio is not None:
        ev += f"; spike ratio {ratio}x"
    chg = record.get("volume_change_since_move_pct")
    if chg is not None:
        ev += f"; change since move {chg:+.0f}%"
    warn = "Volume not confirmed" if label == "Not confirmed" else _warn_low(score)
    return score, ev, warn


def _eval_move_attribution(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    driver = record.get("likely_move_driver") or "Unknown"
    score = cqa._score_move_attribution(record)
    ev = f"Likely move driver: {driver}"
    signals = record.get("move_driver_signals") or []
    if signals:
        ev += f"; signals: {', '.join(str(s) for s in signals[:4])}"
    warn = "Driver unconfirmed" if driver == "Unknown" else _warn_low(score)
    return score, ev, warn


def _eval_recency(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    ctype = record.get("catalyst_type") or "unknown"
    quality = record.get("move_quality") or "Unknown"
    if ctype == "unknown" and quality == "Unknown":
        return None, "Catalyst type and move quality unknown", "Missing catalyst classification"
    score = cqa._score_catalyst_recency(record)
    return score, f"catalyst_type={ctype}; move_quality={quality}", _warn_low(score)


def _eval_data_completeness(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    score = cqa._score_data_completeness(record)
    integrations = record.get("data_integrations") or {}
    ev = (
        f"Integrations: earnings={integrations.get('earnings', 'missing')}, "
        f"catalyst_research={integrations.get('catalyst_research', 'missing')}, "
        f"quartr_override={integrations.get('quartr_research', 'missing')}, "
        f"move={integrations.get('move_attribution', 'missing')}"
    )
    return score, ev, _warn_low(score)


_CATEGORY_EVALUATORS = {
    "earnings_date_context": _eval_earnings_date,
    "earnings_reaction": _eval_earnings_reaction,
    "guidance_quality": _eval_guidance,
    "management_tone": _eval_management_tone,
    "analyst_question_risk": _eval_analyst_questions,
    "quartr_notes": _eval_quartr_notes,
    "news_catalyst": _eval_news,
    "sector_alignment": _eval_sector,
    "market_alignment": _eval_market,
    "volume_confirmation": _eval_volume,
    "move_attribution": _eval_move_attribution,
    "catalyst_recency": _eval_recency,
    "data_completeness": _eval_data_completeness,
}


def build_special_catalyst_evidence(*, mode: str) -> List[Dict[str, Any]]:
    if mode == "etf":
        evidence = "ETF — earnings/Catalyst Research blueprint not applicable"
        warning = "ETF Catalyst N/A"
    else:
        evidence = "Insufficient ticker context"
        warning = "Missing catalyst inputs"
    return [
        _evidence_row(key, score=None, evidence=evidence, warning=warning, missing=True)
        for key in CATALYST_QUARTR_CATEGORY_KEYS
    ]


def build_catalyst_evidence_table(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for key in CATALYST_QUARTR_CATEGORY_KEYS:
        evaluator = _CATEGORY_EVALUATORS[key]
        score, evidence, warning = evaluator(record)
        missing = score is None
        rows.append(
            _evidence_row(
                key,
                score=score,
                evidence=evidence,
                warning=warning,
                missing=missing,
            )
        )
    return rows


def derive_top_catalyst_strengths(
    evidence_table: List[Dict[str, Any]],
    *,
    limit: int = 3,
    min_score: float = 65.0,
) -> List[str]:
    scored = [
        r for r in evidence_table if r.get("score") is not None and float(r["score"]) >= min_score
    ]
    scored.sort(key=lambda r: float(r["score"]), reverse=True)
    return [str(r["category"]) for r in scored[:limit]]


def derive_top_catalyst_risks(
    evidence_table: List[Dict[str, Any]],
    *,
    limit: int = 3,
    max_score: float = 50.0,
) -> List[str]:
    weak = [r for r in evidence_table if r.get("score") is not None and float(r["score"]) < max_score]
    weak.sort(key=lambda r: float(r["score"]))
    names = [str(r["category"]) for r in weak[:limit]]
    for row in evidence_table:
        if row.get("missing_data") and "document context" in str(row.get("warning", "")).lower():
            label = "Catalyst Research"
            if label not in names:
                names.append(label)
        elif row.get("missing_data") and row.get("category") not in names and len(names) < limit:
            names.append(f"{row['category']} (missing)")
    return names[:limit]


def derive_missing_catalyst_inputs(evidence_table: List[Dict[str, Any]]) -> List[str]:
    missing = [str(r["category"]) for r in evidence_table if r.get("missing_data")]
    if any("document context" in str(r.get("warning", "")).lower() for r in evidence_table):
        if "Catalyst Research" not in missing and "Bullish / Bearish Quartr Notes" not in missing:
            missing.append("Catalyst Research")
    return sorted(set(missing))


def short_foundation_label(label: str) -> str:
    mapping = {
        "Strong Catalyst Context": "Strong",
        "Supportive Catalyst Context": "Supportive",
        "Mixed / Unconfirmed Catalyst": "Mixed",
        "Weak Catalyst Context": "Weak",
        "Insufficient Catalyst Data": "Insufficient",
        "ETF Catalyst N/A": "ETF N/A",
    }
    return mapping.get(label, label.split("/")[0].strip()[:12])


def format_catalyst_compact_console(record: Dict[str, Any]) -> str:
    """One-line catalyst summary for compact console (Phase O2)."""
    cat = (record.get("analyst_reports") or {}).get("catalyst_quartr") or {}
    foundation = (
        cat.get("catalyst_foundation_label")
        or record.get("catalyst_foundation_label")
        or "—"
    )
    short = short_foundation_label(str(foundation))
    grade = cat.get("catalyst_grade") or record.get("catalyst_letter_grade") or "?"
    score = cat.get("catalyst_score")
    if score is None:
        score = record.get("catalyst_composite_score")
    score_txt = f"{score:.0f}/100" if score is not None else "N/A"
    driver = cat.get("move_driver") or record.get("likely_move_driver") or "Unknown"
    strengths = cat.get("top_catalyst_strengths") or cat.get("catalyst_strengths") or []
    missing = cat.get("missing_catalyst_inputs") or []
    s_txt = ", ".join(strengths[:3]) if strengths else "none highlighted"
    m_txt = ", ".join(missing[:3]) if missing else "none"
    if any("Catalyst Research" in str(m) for m in missing) and "Catalyst Research" not in m_txt:
        m_txt = "Catalyst Research" if m_txt == "none" else f"{m_txt}, Catalyst Research"
    return (
        f"Catalyst: {short} {grade} {score_txt} | Driver: {driver} | "
        f"Strengths: {s_txt} | Missing: {m_txt}"
    )
