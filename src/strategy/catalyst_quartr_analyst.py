"""
Phase O1 — Catalyst / Quartr Analyst blueprint (locked 13-category rubric).

Uses Phase I catalyst, Phase J Quartr manual notes, and Phase K move attribution only.
Never invents missing Quartr or earnings data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from configs.catalyst_quartr_blueprint import (
    CATALYST_COMPOSITE_BANDS,
    CATALYST_QUARTR_CATEGORY_KEYS,
    CATALYST_QUARTR_CATEGORY_WEIGHTS,
    CONFIDENCE_THRESHOLDS,
    MOVE_DRIVER_LABELS,
    SPECIAL_CATALYST_LABELS,
)
from configs.catalyst_intelligence import EARNINGS_RECENCY_DAYS
from src.strategy.company_evaluation import is_etf_instrument


def _clamp(score: float) -> float:
    return round(max(0.0, min(100.0, score)), 2)


def _document_context_available(record: Dict[str, Any]) -> bool:
    try:
        from src.strategy.catalyst_research_engine import is_document_context_available

        return is_document_context_available(record)
    except Exception:
        return bool(
            record.get("document_context_available")
            or record.get("quartr_summary_available")
            or record.get("sec_filings_available")
            or record.get("catalyst_research_available")
        )


def _weight_map() -> Dict[str, int]:
    return {str(c["key"]): int(c["weight"]) for c in CATALYST_QUARTR_CATEGORY_WEIGHTS}


def _category_name(key: str) -> str:
    for cat in CATALYST_QUARTR_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return str(cat["name"])
    return key.replace("_", " ").title()


def _to_date(value: Any):
    try:
        import pandas as pd

        if hasattr(value, "date"):
            return value.date()
        return pd.to_datetime(value).date()
    except Exception:
        return None


def _score_earnings_date_context(record: Dict[str, Any]) -> Optional[float]:
    last = record.get("last_earnings_date") or record.get("quartr_earnings_date")
    nxt = record.get("next_earnings_date")
    if not last and not nxt:
        return None
    score = 45.0
    if last:
        dt = _to_date(last)
        if dt:
            days = (datetime.now().date() - dt).days
            if days <= EARNINGS_RECENCY_DAYS:
                score += 40.0
            elif days <= 30:
                score += 25.0
            elif days <= 90:
                score += 12.0
    if nxt:
        score += 10.0
    return _clamp(score)


def _score_earnings_reaction(record: Dict[str, Any]) -> Optional[float]:
    label = record.get("earnings_reaction_label")
    if not label or label == "Missing Data":
        return None
    mapping = {
        "Strong Positive Reaction": 92.0,
        "Weak Positive Reaction": 72.0,
        "Negative Reaction": 28.0,
        "Faded Earnings Move": 38.0,
        "No Clear Reaction": 48.0,
    }
    return _clamp(mapping.get(label, 50.0))


def _score_guidance_quality(record: Dict[str, Any]) -> Optional[float]:
    guidance = record.get("guidance_comment") or record.get("tv_guidance_proxy") or ""
    summary = (
        (record.get("quartr_research_summary") or "")
        + str(record.get("catalyst_research_summary") or "")
        + str(guidance)
    )
    if not summary.strip():
        tv = record.get("tv_equivalent_enrichment") or {}
        if tv.get("guidance_proxy_available") or record.get("tradingview_equivalent_connected"):
            return 52.0
        if not _document_context_available(record):
            return None
        return None
    lower = summary.lower()
    if any(w in lower for w in ("raise", "raised", "above", "strong outlook", "upside", "buy", "overweight")):
        return 82.0
    if any(w in lower for w in ("cut", "lower", "below", "weak outlook", "headwind", "sell", "underweight")):
        return 32.0
    if "guidance" in lower or "outlook" in lower or "consensus" in lower or "estimate" in lower:
        return 58.0
    return 50.0


def _score_management_tone(record: Dict[str, Any]) -> Optional[float]:
    tone = record.get("management_tone_label")
    if not tone or tone == "Unknown":
        if not _document_context_available(record):
            return None
        return 45.0
    mapping = {
        "Bullish": 85.0,
        "Neutral": 55.0,
        "Defensive": 42.0,
        "Concerning": 25.0,
    }
    return _clamp(mapping.get(tone, 50.0))


def _score_analyst_question_risk(record: Dict[str, Any]) -> Optional[float]:
    if not _document_context_available(record):
        return None
    risks = (record.get("key_risks") or "") + (record.get("analyst_questions_summary") or "")
    if not risks.strip():
        return 55.0
    lower = risks.lower()
    if any(w in lower for w in ("lawsuit", "regulatory", "margin pressure", "churn", "miss")):
        return 30.0
    if any(w in lower for w in ("competition", "caution", "uncertain")):
        return 42.0
    return 65.0


def _score_quartr_notes(record: Dict[str, Any]) -> Optional[float]:
    if not _document_context_available(record):
        return None
    bull = (record.get("quartr_bullish_points") or "").strip()
    bear = (record.get("quartr_bearish_points") or "").strip()
    if not bull and not bear:
        summary = (record.get("quartr_research_summary") or "") + (
            record.get("sec_document_summary") or ""
        )
        if len(summary) < 20:
            return 40.0
        return 52.0
    bl, br = len(bull), len(bear)
    if bl > br * 1.4 and bl > 15:
        return 80.0
    if br > bl * 1.4 and br > 15:
        return 35.0
    if bl > 10 and br > 10:
        return 52.0
    return 58.0


def _score_news_catalyst(record: Dict[str, Any]) -> Optional[float]:
    sources = record.get("data_sources") or {}
    if str(sources.get("news", "")).lower() != "available":
        return None
    ctype = record.get("catalyst_type") or ""
    if ctype in ("news hype",):
        return 62.0
    if record.get("news_headline") or record.get("top_news_title"):
        return 68.0
    return 55.0


def _score_sector_alignment(record: Dict[str, Any]) -> Optional[float]:
    val = record.get("sector_aligned")
    if val is True:
        return 82.0
    if val is False:
        return 35.0
    return None


def _score_market_alignment(record: Dict[str, Any]) -> Optional[float]:
    val = record.get("market_aligned")
    if val is True:
        return 78.0
    if val is False:
        return 38.0
    return None


def _score_volume_confirmation(record: Dict[str, Any]) -> Optional[float]:
    label = record.get("volume_confirmation")
    if not label or label == "Missing":
        ratio = record.get("catalyst_volume_spike_ratio")
        if ratio is not None:
            try:
                r = float(ratio)
                if r >= 1.35:
                    return 80.0
                if r >= 1.15:
                    return 58.0
            except (TypeError, ValueError):
                pass
        return None
    if label == "Confirmed":
        return 85.0
    if label == "Not confirmed":
        return 42.0
    return None


def _score_move_attribution(record: Dict[str, Any]) -> Optional[float]:
    driver = record.get("likely_move_driver") or "Unknown"
    if driver not in MOVE_DRIVER_LABELS:
        return None
    mapping = {
        "Earnings-driven": 88.0,
        "Guidance-driven": 82.0,
        "Sector-driven": 75.0,
        "Momentum/volume-driven": 72.0,
        "News-driven": 65.0,
        "Technical-only": 48.0,
        "Mixed": 55.0,
        "Unknown": 25.0,
    }
    return _clamp(mapping.get(driver, 40.0))


def _score_catalyst_recency(record: Dict[str, Any]) -> Optional[float]:
    ctype = record.get("catalyst_type") or "unknown"
    quality = record.get("move_quality") or "Unknown"
    if ctype == "unknown" and quality == "Unknown":
        return None
    score = 50.0
    if ctype in ("earnings", "guidance"):
        score += 30.0
    elif ctype in ("sector momentum", "unusual volume", "macro move"):
        score += 20.0
    elif ctype != "unknown":
        score += 10.0
    if quality in ("Fundamental Move", "Sector-Driven Move"):
        score += 15.0
    elif quality in ("Weak / Unconfirmed Move",):
        score -= 15.0
    return _clamp(score)


def _score_data_completeness(record: Dict[str, Any]) -> float:
    integrations = record.get("data_integrations") or {}
    sources = record.get("data_sources") or {}
    checks = [
        integrations.get("earnings") not in (None, "", "missing"),
        integrations.get("catalyst_research") == "available"
        or integrations.get("quartr_research") == "available",
        integrations.get("move_attribution") in ("available", "partial", "etf_context"),
        str(sources.get("news", "")).lower() == "available",
        record.get("catalyst_summary") is not None,
        record.get("move_attribution_summary") is not None,
    ]
    avail = sum(1 for c in checks if c)
    return _clamp(35.0 + avail * 11.0)


_CATEGORY_SCORERS = {
    "earnings_date_context": _score_earnings_date_context,
    "earnings_reaction": _score_earnings_reaction,
    "guidance_quality": _score_guidance_quality,
    "management_tone": _score_management_tone,
    "analyst_question_risk": _score_analyst_question_risk,
    "quartr_notes": _score_quartr_notes,
    "news_catalyst": _score_news_catalyst,
    "sector_alignment": _score_sector_alignment,
    "market_alignment": _score_market_alignment,
    "volume_confirmation": _score_volume_confirmation,
    "move_attribution": _score_move_attribution,
    "catalyst_recency": _score_catalyst_recency,
    "data_completeness": _score_data_completeness,
}


def _composite_from_categories(category_scores: Dict[str, Optional[float]]) -> Tuple[float, List[str]]:
    weights = _weight_map()
    total_w = 0.0
    weighted = 0.0
    missing: List[str] = []
    for key in CATALYST_QUARTR_CATEGORY_KEYS:
        score = category_scores.get(key)
        w = weights[key]
        if score is None:
            missing.append(key)
            continue
        total_w += w
        weighted += score * w
    if total_w <= 0:
        return 0.0, missing
    return _clamp(weighted / total_w), missing


def _band(composite: float) -> Tuple[str, str]:
    for threshold, label, grade in CATALYST_COMPOSITE_BANDS:
        if composite >= threshold:
            return label, grade
    return "Insufficient Catalyst Data", "F"


def _confidence_label(
    coverage: float,
    missing_quartr: bool,
    driver: str,
    *,
    catalyst_type: str = "",
) -> str:
    if driver == "Unknown" or coverage < CONFIDENCE_THRESHOLDS["medium"]:
        return "low"
    if missing_quartr and (
        driver in ("Earnings-driven", "Guidance-driven")
        or catalyst_type in ("earnings", "guidance")
    ):
        return "low"
    if coverage >= CONFIDENCE_THRESHOLDS["high"]:
        return "high"
    if coverage >= CONFIDENCE_THRESHOLDS["medium"]:
        return "medium"
    return "low"


def _strengths_risks(
    category_scores: Dict[str, Optional[float]],
    record: Dict[str, Any],
) -> Tuple[List[str], List[str]]:
    strengths: List[str] = []
    risks: List[str] = []
    for key, score in category_scores.items():
        if score is None:
            continue
        name = _category_name(key)
        if score >= 75:
            strengths.append(name)
        elif score <= 40:
            risks.append(name)
    driver = record.get("likely_move_driver") or "Unknown"
    if driver in ("Earnings-driven", "Sector-driven", "Momentum/volume-driven"):
        strengths.append(f"Move driver: {driver}")
    elif driver == "Unknown":
        risks.append("Move driver unconfirmed")
    if record.get("quartr_summary_available"):
        strengths.append("Manual Quartr override on file")
    elif record.get("catalyst_research_available"):
        src = record.get("catalyst_research_source") or "automated"
        strengths.append(f"Catalyst Research on file ({src})")
    elif record.get("tradingview_equivalent_connected"):
        strengths.append("TV-MIRROR1 connected (TradingView-equivalent data)")
    elif record.get("sec_filings_available"):
        strengths.append("SEC EDGAR filings on file (8-K/10-Q/10-K)")
    else:
        risks.append("No Catalyst Research document context")
    warnings = record.get("catalyst_warnings") or []
    for w in warnings[:2]:
        if w not in risks:
            risks.append(str(w)[:80])
    return strengths[:6], risks[:6]


def _missing_inputs(missing: List[str], record: Dict[str, Any]) -> List[str]:
    out = [_category_name(k) for k in missing]
    if not _document_context_available(record):
        out.append("Catalyst Research document context")
    if not record.get("last_earnings_date") and not record.get("next_earnings_date") and not record.get("quartr_earnings_date"):
        out.append("Earnings date context")
    return sorted(set(out))


def _confidence_explanation(
    coverage: float,
    conf: str,
    record: Dict[str, Any],
    missing_inputs: List[str],
) -> str:
    driver = record.get("likely_move_driver") or "Unknown"
    parts = [f"Catalyst desk confidence {conf} ({coverage:.0%} category coverage)."]
    if not _document_context_available(record):
        parts.append("Catalyst Research document context missing — earnings/guidance categories down-weighted.")
    elif not record.get("quartr_summary_available") and record.get("catalyst_research_available"):
        parts.append(record.get("catalyst_research_attribution") or "Automated Catalyst Research in use.")
    parts.append(f"Attributed move driver: {driver}.")
    if missing_inputs:
        parts.append(f"Missing: {', '.join(missing_inputs[:4])}.")
    return " ".join(parts)


def _catalyst_display_label(record: Dict[str, Any], foundation_label: str) -> str:
    driver = record.get("likely_move_driver") or "Unknown"
    quality = record.get("move_quality") or "Unknown"
    ctype = record.get("catalyst_type") or "unknown"
    if foundation_label and foundation_label not in ("Insufficient Catalyst Data", "ETF Catalyst N/A"):
        return f"{driver} / {quality}"
    if quality != "Unknown":
        return f"{ctype} / {quality}"
    return driver


def _guidance_summary(record: Dict[str, Any]) -> Optional[str]:
    if not _document_context_available(record):
        return "Catalyst Research document context missing — guidance not scored."
    summary = (record.get("quartr_research_summary") or record.get("catalyst_research_summary") or "")
    if record.get("guidance_comment"):
        return str(record.get("guidance_comment"))[:200]
    if "guidance" in summary.lower() or "outlook" in summary.lower():
        return "Guidance/outlook discussed in Catalyst Research summary."
    if record.get("guidance_comment"):
        return str(record.get("guidance_comment"))[:200]
    return "No explicit guidance line in stored Quartr summary."


def apply_catalyst_quartr_blueprint(record: Dict[str, Any]) -> Dict[str, Any]:
    """Apply O1 blueprint metadata to a scan record (does not change Phase I catalyst_score)."""
    ticker = str(record.get("ticker") or "").upper()
    if not ticker:
        return {}

    if is_etf_instrument(ticker, record):
        from src.strategy.catalyst_evidence import build_special_catalyst_evidence

        label, grade = SPECIAL_CATALYST_LABELS["etf"]
        evidence_table = build_special_catalyst_evidence(mode="etf")
        return {
            "catalyst_blueprint": {
                "blueprint_version": "O2",
                "category_scores": {},
                "missing_data": list(CATALYST_QUARTR_CATEGORY_KEYS),
                "coverage_ratio": 0.0,
                "catalyst_composite": None,
                "catalyst_foundation_label": label,
                "catalyst_letter_grade": grade,
                "catalyst_evidence": evidence_table,
            },
            "catalyst_foundation_label": label,
            "catalyst_letter_grade": grade,
            "_catalyst_strengths": [],
            "_catalyst_risks": ["ETF — earnings/Catalyst Research N/A"],
            "_missing_catalyst_inputs": ["Earnings context", "Catalyst Research"],
            "_catalyst_confidence": "low",
            "_catalyst_confidence_explanation": "ETF instrument — use sector/volume context only.",
        }

    category_scores: Dict[str, Optional[float]] = {}
    for key in CATALYST_QUARTR_CATEGORY_KEYS:
        scorer = _CATEGORY_SCORERS[key]
        category_scores[key] = scorer(record)

    composite, missing = _composite_from_categories(category_scores)
    weights = _weight_map()
    covered_w = sum(weights[k] for k in CATALYST_QUARTR_CATEGORY_KEYS if k not in missing)
    coverage = covered_w / 100.0 if covered_w else 0.0

    foundation_label, letter_grade = _band(composite)
    driver = record.get("likely_move_driver") or "Unknown"
    missing_quartr = not _document_context_available(record)
    conf = _confidence_label(
        coverage,
        missing_quartr,
        driver,
        catalyst_type=str(record.get("catalyst_type") or ""),
    )
    strengths, risks = _strengths_risks(category_scores, record)
    missing_inputs = _missing_inputs(missing, record)
    conf_explanation = _confidence_explanation(coverage, conf, record, missing_inputs)

    from src.strategy.catalyst_evidence import (
        build_catalyst_evidence_table,
        derive_missing_catalyst_inputs,
        derive_top_catalyst_risks,
        derive_top_catalyst_strengths,
    )

    evidence_table = build_catalyst_evidence_table(record)
    top_strengths = derive_top_catalyst_strengths(evidence_table)
    top_risks = derive_top_catalyst_risks(evidence_table)
    missing_inputs = derive_missing_catalyst_inputs(evidence_table) or missing_inputs

    blueprint = {
        "blueprint_version": "O2",
        "category_scores": {k: v for k, v in category_scores.items() if v is not None},
        "missing_data": missing,
        "coverage_ratio": round(coverage, 3),
        "catalyst_composite": composite,
        "catalyst_foundation_label": foundation_label,
        "catalyst_letter_grade": letter_grade,
        "catalyst_confidence_explanation": conf_explanation,
        "catalyst_evidence": evidence_table,
        "top_catalyst_strengths": top_strengths,
        "top_catalyst_risks": top_risks,
        "missing_catalyst_inputs": missing_inputs,
    }

    return {
        "catalyst_blueprint": blueprint,
        "catalyst_foundation_label": foundation_label,
        "catalyst_letter_grade": letter_grade,
        "catalyst_composite_score": composite,
        "_catalyst_strengths": strengths,
        "_catalyst_risks": risks,
        "_top_catalyst_strengths": top_strengths,
        "_top_catalyst_risks": top_risks,
        "_catalyst_evidence": evidence_table,
        "_missing_catalyst_inputs": missing_inputs,
        "_catalyst_confidence": conf,
        "_catalyst_confidence_explanation": conf_explanation,
    }


def build_catalyst_quartr_analyst_report(record: Dict[str, Any]) -> Dict[str, Any]:
    """Build analyst_reports.catalyst_quartr desk payload (Phase O1)."""
    if not record.get("catalyst_blueprint"):
        record = {**record, **apply_catalyst_quartr_blueprint(record)}

    blueprint = record.get("catalyst_blueprint") or {}
    category_scores = blueprint.get("category_scores") or {}
    evidence = blueprint.get("catalyst_evidence") or record.get("_catalyst_evidence") or []
    strengths = (
        blueprint.get("top_catalyst_strengths")
        or record.get("_top_catalyst_strengths")
        or record.get("_catalyst_strengths")
        or []
    )
    risks = (
        blueprint.get("top_catalyst_risks")
        or record.get("_top_catalyst_risks")
        or record.get("_catalyst_risks")
        or []
    )
    missing_inputs = (
        blueprint.get("missing_catalyst_inputs")
        or record.get("_missing_catalyst_inputs")
        or []
    )
    conf = record.get("_catalyst_confidence") or "low"
    conf_explanation = (
        blueprint.get("catalyst_confidence_explanation")
        or record.get("_catalyst_confidence_explanation")
        or ""
    )

    composite = blueprint.get("catalyst_composite")
    desk_score = composite if composite is not None else record.get("catalyst_score")
    grade = record.get("catalyst_letter_grade") or blueprint.get("catalyst_letter_grade") or "N/A"
    foundation = record.get("catalyst_foundation_label") or blueprint.get("catalyst_foundation_label") or "Insufficient Catalyst Data"
    catalyst_label = _catalyst_display_label(record, foundation)

    primary_summary = record.get("catalyst_summary") or record.get("move_attribution_summary")
    if not primary_summary:
        primary_summary = "Catalyst desk: insufficient catalyst context — treat move as unconfirmed."

    desk_summary = (
        f"Catalyst desk: {foundation} ({grade})"
        f"{f' — score {desk_score:.0f}/100' if desk_score is not None else ''}. "
        f"{primary_summary}"
    )
    if conf_explanation:
        desk_summary = f"{desk_summary} {conf_explanation}"

    return {
        "catalyst_score": desk_score,
        "catalyst_grade": grade,
        "catalyst_label": catalyst_label,
        "move_driver": record.get("likely_move_driver"),
        "earnings_reaction": record.get("earnings_reaction_label"),
        "management_tone": record.get("management_tone_label"),
        "guidance_summary": _guidance_summary(record),
        "quartr_notes_summary": record.get("quartr_research_summary"),
        "category_scores": category_scores,
        "catalyst_evidence": evidence,
        "catalyst_strengths": strengths,
        "catalyst_risks": risks,
        "top_catalyst_strengths": strengths,
        "top_catalyst_risks": risks,
        "missing_catalyst_inputs": missing_inputs,
        "catalyst_confidence": conf,
        "catalyst_confidence_explanation": conf_explanation,
        "catalyst_foundation_label": foundation,
        "catalyst_summary": desk_summary,
        # Backward-compatible legacy fields
        "catalyst_type": record.get("catalyst_type"),
        "move_quality": record.get("move_quality"),
        "likely_move_driver": record.get("likely_move_driver"),
        "earnings_reaction_label": record.get("earnings_reaction_label"),
        "management_tone_label": record.get("management_tone_label"),
        "quartr_research_summary": record.get("quartr_research_summary"),
        "move_attribution_summary": record.get("move_attribution_summary"),
    }
