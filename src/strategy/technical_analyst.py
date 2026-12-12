"""
Phase N1 — Technical Analyst blueprint (locked 13-category rubric).

Reads existing scan outputs only — does not change rules_grader or indicators.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.research_labels import display_setup_grade
from configs.technical_blueprint import (
    BACKTEST_EDGE_SCORES,
    CONFIDENCE_THRESHOLDS,
    SETUP_GRADE_RESEARCH_LABELS,
    TECHNICAL_CATEGORY_KEYS,
    TECHNICAL_CATEGORY_WEIGHTS,
    TECHNICAL_COMPOSITE_BANDS,
)

def _infer_setup_type(record: Dict[str, Any]) -> Optional[str]:
    meta = record.get("rules_metadata") or {}
    if meta.get("reversal_setup"):
        return "reversal"
    if meta.get("counter_trend"):
        return "counter-trend"
    bias = str(record.get("trade_bias") or "").lower()
    if bias == "long":
        return "bullish continuation"
    if bias == "short":
        return "bearish continuation"
    return None


def _support_resistance_summary(record: Dict[str, Any], discount: str) -> str:
    parts = [f"Discount context: {discount}"]
    if record.get("nearest_support") is not None:
        parts.append(f"nearest support {record.get('nearest_support')}")
    if record.get("distance_from_20d_low") is not None:
        parts.append(f"{record.get('distance_from_20d_low')}% above 20d low")
    levels = record.get("key_levels") or {}
    sup = levels.get("support") or []
    res = levels.get("resistance") or []
    if sup:
        parts.append(f"support levels {sup[:2]}")
    if res:
        parts.append(f"resistance levels {res[:2]}")
    return "; ".join(parts)



def _clamp(score: float) -> float:
    return round(max(0.0, min(100.0, score)), 2)


def _weight_map() -> Dict[str, int]:
    return {str(c["key"]): int(c["weight"]) for c in TECHNICAL_CATEGORY_WEIGHTS}


def _category_name(key: str) -> str:
    for cat in TECHNICAL_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return str(cat["name"])
    return key.replace("_", " ").title()


def _tf(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("technical_features") or {}


def _meta(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("rules_metadata") or {}


def _risk_plan(record: Dict[str, Any]) -> Dict[str, Any]:
    return record.get("risk_plan") or {}


def _ohlcv_missing(record: Dict[str, Any]) -> bool:
    if record.get("data_status") == "BAD_DATA":
        return True
    sources = record.get("data_sources") or {}
    if sources.get("market_data") == "missing":
        return True
    price = record.get("current_price") or record.get("latest_close")
    if price is None or price == 0:
        tf = _tf(record)
        if not tf.get("rsi") and record.get("primary_trend") in (None, "", "unknown"):
            return True
    reason = str(record.get("reason") or "").lower()
    if "insufficient market data" in reason or "missing ohlcv" in reason:
        return True
    return False


def _score_trend_structure(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    trend = str(record.get("primary_trend") or "").lower()
    if not trend or trend == "unknown":
        return None, "primary trend not set on record", "Missing trend"
    strength = _tf(record).get("trend_strength")
    score = 50.0
    if "strong" in trend:
        score = 88.0
    elif trend in ("bullish", "bearish"):
        score = 72.0
    elif trend == "sideways":
        score = 42.0
    if strength is not None:
        try:
            s = float(strength)
            if s >= 0.6:
                score += 8.0
            elif s < 0.35:
                score -= 10.0
        except (TypeError, ValueError):
            if str(strength).lower() in ("strong", "high"):
                score += 6.0
            elif str(strength).lower() in ("weak", "low"):
                score -= 8.0
    warn = "Sideways or weak trend structure" if score < 50 else ""
    ev = f"Primary trend {record.get('primary_trend')}"
    if strength is not None:
        ev += f"; trend strength {strength}"
    return _clamp(score), ev, warn


def _score_market_phase(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    phase = record.get("market_phase")
    if not phase or phase == "unknown":
        return None, "market phase not set", "Missing market phase"
    aligned = _meta(record).get("phase_aligned")
    score = 70.0 if aligned else 48.0
    if phase in ("public_participation", "accumulation"):
        score += 8.0 if aligned else -5.0
    elif phase in ("distribution", "markdown"):
        score -= 8.0
    warn = "Phase not aligned with primary trend" if not aligned else ""
    return _clamp(score), f"Market phase {phase}; phase_aligned={aligned}", warn


def _score_price_action(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    confirmed = _meta(record).get("price_action_confirmed")
    if confirmed is None:
        return None, "price_action_confirmed not in rules_metadata", "Missing price action flag"
    score = 82.0 if confirmed else 38.0
    warn = "Price action not confirmed by rules grader" if not confirmed else ""
    return score, f"Rules grader price_action_confirmed={confirmed}", warn


def _score_pattern_quality(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    patterns = record.get("patterns") or []
    if not patterns:
        return 45.0, "No high-confidence patterns tagged on record", "No patterns tagged"
    score = 55.0 + min(len(patterns), 4) * 8.0
    grade = record.get("setup_label")
    if grade == "A":
        score += 12.0
    elif grade == "B":
        score += 6.0
    warn = "" if score >= 55 else "Weak pattern context"
    return _clamp(score), f"Patterns tagged: {', '.join(str(p) for p in patterns[:5])}", warn


def _score_volume_confirmation(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    vol = record.get("volume_confirmation") or _tf(record).get("volume_confirmation")
    if vol is None or vol == "":
        return None, "volume confirmation not on record", "Missing volume confirmation"
    v = str(vol).lower()
    if v in ("yes", "confirmed"):
        return 85.0, f"Volume confirmation: {vol}", ""
    if v in ("no", "not confirmed"):
        return 32.0, f"Volume confirmation: {vol}", "Weak volume — move lacks confirmation"
    if v in ("unclear", "missing"):
        return 48.0, f"Volume confirmation: {vol}", "Volume confirmation unclear"
    return 55.0, f"Volume confirmation: {vol}", ""


def _score_support_resistance(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    price = record.get("current_price") or record.get("latest_close")
    support = record.get("nearest_support")
    levels = record.get("key_levels") or {}
    if not support and not (levels.get("support") or levels.get("resistance")):
        return None, "support/resistance levels not on record", "Missing S/R context"
    score = 60.0
    dist = record.get("distance_from_20d_low")
    if dist is not None:
        try:
            d = float(dist)
            if d <= 8:
                score += 18.0
            elif d <= 20:
                score += 8.0
            else:
                score -= 8.0
        except (TypeError, ValueError):
            pass
    if support is not None:
        score += 8.0
    discount = record.get("discount_label") or ""
    ev = _support_resistance_summary(record, discount)
    warn = "Extended far from lows — poor S/R context" if dist is not None and float(dist) > 25 else ""
    return _clamp(score), ev, warn


def _score_risk_invalidation(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    rp = _risk_plan(record)
    inv_q = rp.get("invalidation_quality") or record.get("invalidation_quality")
    inv_price = rp.get("invalidation_price")
    if inv_q is None and inv_price is None:
        return None, "invalidation not defined on risk_plan", "Missing invalidation"
    q = str(inv_q or "MISSING").upper()
    score = {"GOOD": 88.0, "OK": 75.0, "ACCEPTABLE": 65.0, "BAD": 30.0, "MISSING": 40.0}.get(q, 50.0)
    warn = "Invalidation quality weak" if q in ("BAD", "MISSING") else ""
    ev = f"Invalidation {inv_price} quality {inv_q or 'MISSING'}"
    return score, ev, warn


def _score_rr_quality(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    rp = _risk_plan(record)
    rr_q = rp.get("rr_quality") or record.get("rr_quality")
    rr = rp.get("risk_reward_ratio") or record.get("risk_reward_ratio")
    if rr_q is None and rr is None:
        return None, "R/R not computed on risk_plan", "Missing R/R"
    q = str(rr_q or "MISSING").upper()
    score = {"GOOD": 90.0, "OK": 78.0, "ACCEPTABLE": 62.0, "BAD": 22.0, "MISSING": 35.0}.get(q, 45.0)
    warn = "Bad R/R — research gate concern" if q == "BAD" else ""
    ev = f"R/R ratio {rr if rr is not None else 'N/A'}; rr_quality={rr_q or 'MISSING'}"
    return score, ev, warn


def _score_timeframe_alignment(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    tfs = record.get("best_timeframes")
    if isinstance(tfs, list) and tfs:
        return 78.0, f"Backtest best timeframes: {', '.join(str(t) for t in tfs[:3])}", ""
    if record.get("backtest_context_available"):
        return 58.0, "Backtest context present without explicit timeframe rank", ""
    return None, "timeframe alignment not available (no backtest timeframes)", "Missing timeframe context"


def _score_backtest_dependability(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    edge = record.get("historical_dependability_label") or "INSUFFICIENT"
    if not record.get("backtest_context_available") and edge == "INSUFFICIENT":
        return None, "backtest context not attached to record", "Missing backtest context"
    score = BACKTEST_EDGE_SCORES.get(str(edge).upper())
    if score is None:
        score = 50.0
    warn = "Backtest desk flags AVOID — technical caution" if edge == "AVOID" else ""
    if edge == "WEAK":
        warn = warn or "Historically weak pattern evidence"
    return score, f"Historical dependability {edge}", warn


def _score_false_breakout_risk(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    rate = record.get("historical_false_breakout_rate")
    if rate is None:
        if not record.get("backtest_context_available"):
            return None, "false breakout rate not on record", "Missing backtest stats"
        return 55.0, "Backtest attached but false breakout rate N/A", ""
    try:
        fb = float(rate)
    except (TypeError, ValueError):
        return None, "false breakout rate invalid", "Missing backtest stats"
    score = _clamp(100.0 - fb * 1.1)
    warn = "High historical false breakout rate" if fb >= 50 else ""
    return score, f"Historical false breakout rate {fb:.1f}%", warn


def _score_discount_extension(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    label = record.get("discount_label")
    dz = record.get("discount_zone_score")
    if label is None and dz is None:
        return None, "discount zone not enriched on record", "Missing discount context"
    score = float(dz) if dz is not None else 55.0
    if label in ("Extended / Chasing",):
        score = min(score, 35.0)
    elif label in ("Deep Discount", "Near Support", "Accumulation Watch"):
        score = max(score, 65.0)
    warn = "Extended / chasing — poor entry context" if label == "Extended / Chasing" else ""
    return _clamp(score), f"Discount label {label or 'N/A'}; zone score {dz or 'N/A'}", warn


def _score_data_quality(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    status = record.get("data_status") or "UNKNOWN"
    conf = record.get("data_confidence_score")
    if status == "BAD_DATA":
        return 15.0, f"data_status={status}", "BAD_DATA — do not trust chart grades"
    score = 75.0
    if status == "OK":
        score = 88.0
    elif status == "WARNING":
        score = 62.0
    if conf is not None:
        try:
            score = max(score, float(conf) * 100)
        except (TypeError, ValueError):
            pass
    warn = "Data warnings on record" if record.get("data_warnings") else ""
    return _clamp(score), f"data_status={status}; data_confidence={conf}", warn


_CATEGORY_EVALUATORS = {
    "trend_structure": lambda r: _score_trend_structure(r),
    "market_phase": lambda r: _score_market_phase(r),
    "price_action": lambda r: _score_price_action(r),
    "pattern_quality": lambda r: _score_pattern_quality(r),
    "volume_confirmation": lambda r: _score_volume_confirmation(r),
    "support_resistance": lambda r: _score_support_resistance(r),
    "risk_invalidation": lambda r: _score_risk_invalidation(r),
    "rr_quality": lambda r: _score_rr_quality(r),
    "timeframe_alignment": lambda r: _score_timeframe_alignment(r),
    "backtest_dependability": lambda r: _score_backtest_dependability(r),
    "false_breakout_risk": lambda r: _score_false_breakout_risk(r),
    "discount_extension": lambda r: _score_discount_extension(r),
    "data_quality": lambda r: _score_data_quality(r),
}


def evaluate_technical_categories(
    record: Dict[str, Any],
) -> Tuple[Dict[str, Optional[float]], List[str], List[Dict[str, Any]]]:
    """Return scores, missing keys, and evidence-style rows."""
    if _ohlcv_missing(record):
        return _special_technical_evaluation(mode="missing_ohlcv")

    category_scores: Dict[str, Optional[float]] = {}
    missing: List[str] = []
    rows: List[Dict[str, Any]] = []
    for key in TECHNICAL_CATEGORY_KEYS:
        score, evidence, warning = _CATEGORY_EVALUATORS[key](record)
        is_missing = score is None
        if is_missing:
            missing.append(key)
        category_scores[key] = score
        rows.append(
            {
                "category": _category_name(key),
                "category_key": key,
                "score": score,
                "weight": _weight_map()[key],
                "evidence": evidence,
                "missing_data": is_missing,
                "warning": warning or "",
            }
        )
    return category_scores, missing, rows


def _special_technical_evaluation(
    *,
    mode: str,
) -> Tuple[Dict[str, Optional[float]], List[str], List[Dict[str, Any]]]:
    if mode == "missing_ohlcv":
        evidence = "OHLCV / market data missing — technical blueprint not scored"
        warning = "Missing market data"
    else:
        evidence = "Technical blueprint unavailable"
        warning = ""
    scores = {k: None for k in TECHNICAL_CATEGORY_KEYS}
    missing = list(TECHNICAL_CATEGORY_KEYS)
    rows = [
        {
            "category": _category_name(key),
            "category_key": key,
            "score": None,
            "weight": _weight_map()[key],
            "evidence": evidence,
            "missing_data": True,
            "warning": warning,
        }
        for key in TECHNICAL_CATEGORY_KEYS
    ]
    return scores, missing, rows


def compute_blueprint_total(category_scores: Dict[str, Optional[float]]) -> Tuple[Optional[float], float]:
    weights = _weight_map()
    num = 0.0
    den = 0.0
    for key, weight in weights.items():
        score = category_scores.get(key)
        if score is None:
            continue
        num += float(score) * weight
        den += weight
    if den <= 0:
        return None, 0.0
    return _clamp(num / den), den / 100.0


def resolve_composite_band(total: Optional[float]) -> str:
    if total is None:
        return "Weak Evidence"
    for threshold, label in TECHNICAL_COMPOSITE_BANDS:
        if total >= threshold:
            return label
    return "Weak Evidence"


def resolve_confidence_label(coverage: float, missing: List[str]) -> str:
    if coverage >= CONFIDENCE_THRESHOLDS["high"]:
        return "high"
    if coverage >= CONFIDENCE_THRESHOLDS["medium"]:
        return "medium"
    return "low"


def build_technical_strengths_risks(
    category_scores: Dict[str, Optional[float]],
    missing: List[str],
    record: Dict[str, Any],
) -> Tuple[List[str], List[str], List[str], List[str], List[str]]:
    """Returns full strengths, full risks, missing_inputs, top_strengths, top_risks (compact)."""
    ranked = sorted(
        ((k, category_scores[k]) for k in TECHNICAL_CATEGORY_KEYS if category_scores.get(k) is not None),
        key=lambda x: float(x[1]),
        reverse=True,
    )
    strengths = [
        _category_name(k) for k, s in ranked[:3] if float(s) >= 65
    ]
    risks: List[str] = []
    for k, s in ranked[-4:]:
        if float(s) < 50:
            risks.append(f"{_category_name(k)} weak ({float(s):.0f}/100)")
    vol_score = category_scores.get("volume_confirmation")
    if vol_score is not None and vol_score < 50:
        risks.append("Weak volume confirmation")
    rr_score = category_scores.get("rr_quality")
    if rr_score is not None and rr_score < 45:
        risks.append("Bad R/R quality")
    bt = record.get("historical_dependability_label")
    if bt == "AVOID":
        risks.append("Backtest AVOID — technical/backtest caution")
    meta = _meta(record)
    if meta.get("counter_trend"):
        risks.append("Counter-trend vs primary trend")
    for w in record.get("data_warnings") or []:
        if w not in risks:
            risks.append(str(w)[:60])
    missing_inputs = [_category_name(k) for k in missing]
    if not strengths:
        strengths = ["no category above technical threshold"]
    if not risks:
        risks = ["review technical risks and missing inputs"]

    from src.strategy.technical_evidence import (
        compact_risk_labels,
        compact_strength_names,
    )

    top_strengths = compact_strength_names(
        [_category_name(k) for k, s in ranked[:3] if float(s) >= 65]
    )
    top_risks = compact_risk_labels(risks)
    if top_risks and top_risks == ["inputs missing"] and not missing:
        top_risks = []
    return strengths[:5], risks[:8], missing_inputs, top_strengths, top_risks


def build_confidence_explanation(
    *,
    confidence: str,
    coverage: float,
    missing_inputs: List[str],
    record: Dict[str, Any],
) -> str:
    if _ohlcv_missing(record):
        return "OHLCV missing — technical blueprint not applied; rules grade may be No Trade."
    parts = [f"Technical confidence {confidence} — {coverage:.0%} blueprint weight covered."]
    if missing_inputs:
        parts.append(f"Missing: {', '.join(missing_inputs[:5])}")
        if len(missing_inputs) > 5:
            parts.append(f"(+{len(missing_inputs) - 5} more)")
    return " ".join(parts)


def apply_technical_blueprint(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach technical_blueprint fields; does not change setup_label or trade_bias."""
    setup = record.get("setup_label") or "No Trade"
    bias = record.get("trade_bias") or "neutral"
    category_scores, missing, evidence_rows = evaluate_technical_categories(record)
    total, coverage = compute_blueprint_total(category_scores)
    composite = resolve_composite_band(total)
    strengths, risks, missing_inputs, top_strengths, top_risks = build_technical_strengths_risks(
        category_scores, missing, record
    )
    if _ohlcv_missing(record):
        top_strengths = []
        top_risks = ["data missing"]
        missing_inputs = [_category_name(k) for k in TECHNICAL_CATEGORY_KEYS]
    conf_label = resolve_confidence_label(coverage, missing)
    confidence_explanation = build_confidence_explanation(
        confidence=conf_label,
        coverage=coverage,
        missing_inputs=missing_inputs,
        record=record,
    )

    trend = record.get("primary_trend") or "unknown"
    phase = record.get("market_phase") or "unknown"
    patterns = record.get("patterns") or []
    discount = record.get("discount_label") or "No Discount"
    setup_type = record.get("setup_style_category") or _infer_setup_type(record)

    blueprint = {
        "blueprint_version": "N2",
        "category_scores": category_scores,
        "missing_data": missing,
        "coverage_ratio": round(coverage, 3),
        "technical_composite": total,
        "technical_composite_band": composite,
        "rules_grade": setup,
        "rules_grade_research_label": SETUP_GRADE_RESEARCH_LABELS.get(setup, setup),
        "technical_evidence": evidence_rows,
        "top_technical_strengths": top_strengths,
        "top_technical_risks": top_risks,
        "technical_confidence_explanation": confidence_explanation,
    }

    return {
        "technical_blueprint": blueprint,
        "technical_composite_score": total,
        "technical_composite_band": composite,
        "_technical_strengths": strengths,
        "_technical_risks": risks,
        "_top_technical_strengths": top_strengths,
        "_top_technical_risks": top_risks,
        "_missing_technical_inputs": missing_inputs,
        "_technical_confidence": conf_label,
        "_confidence_explanation": confidence_explanation,
        "_technical_confidence_explanation": confidence_explanation,
        # Legacy desk helpers (unchanged strategy fields)
        "_technical_setup_type": setup_type,
        "_technical_trend_summary": f"Trend {trend}; market phase {phase}; bias {bias}.",
        "_technical_pattern_summary": (
            ", ".join(str(p) for p in patterns[:5]) if patterns else "No high-confidence patterns tagged."
        ),
        "_technical_sr_summary": _support_resistance_summary(record, discount),
    }


def build_technical_analyst_report(record: Dict[str, Any]) -> Dict[str, Any]:
    """Build analyst_reports.technical payload (Phase N1)."""
    setup = record.get("setup_label") or "No Trade"
    bias = str(record.get("trade_bias") or "neutral")
    blueprint = record.get("technical_blueprint") or {}
    category_scores = blueprint.get("category_scores") or {}
    missing_data = blueprint.get("missing_data") or []
    missing_inputs = (
        record.get("_missing_technical_inputs")
        or [_category_name(k) for k in missing_data]
    )
    strengths = record.get("_technical_strengths") or []
    risks = record.get("_technical_risks") or list(record.get("data_warnings") or [])
    top_strengths = (
        blueprint.get("top_technical_strengths")
        or record.get("_top_technical_strengths")
        or []
    )
    top_risks = (
        blueprint.get("top_technical_risks")
        or record.get("_top_technical_risks")
        or []
    )
    confidence = record.get("_technical_confidence") or "low"
    confidence_explanation = (
        blueprint.get("technical_confidence_explanation")
        or record.get("_technical_confidence_explanation")
        or record.get("_confidence_explanation")
        or ""
    )
    evidence = blueprint.get("technical_evidence") or []

    if not blueprint:
        updates = apply_technical_blueprint(record)
        record = {**record, **updates}
        blueprint = record.get("technical_blueprint") or {}
        category_scores = blueprint.get("category_scores") or {}
        missing_inputs = record.get("_missing_technical_inputs") or []
        strengths = record.get("_technical_strengths") or []
        risks = record.get("_technical_risks") or []
        top_strengths = record.get("_top_technical_strengths") or []
        top_risks = record.get("_top_technical_risks") or []
        confidence = record.get("_technical_confidence") or "low"
        confidence_explanation = record.get("_technical_confidence_explanation") or ""
        evidence = blueprint.get("technical_evidence") or []

    total = blueprint.get("technical_composite") or record.get("technical_composite_score")
    if total is None and category_scores:
        total, _ = compute_blueprint_total(category_scores)

    trend_summary = record.get("_technical_trend_summary") or ""
    pattern_summary = record.get("_technical_pattern_summary") or ""
    sr_summary = record.get("_technical_sr_summary") or ""
    setup_type = record.get("_technical_setup_type")

    summary = _technical_summary(
        setup=setup,
        bias=bias,
        score=total,
        trend_summary=trend_summary,
        pattern_summary=pattern_summary,
        discount=record.get("discount_label") or "No Discount",
        strengths=top_strengths or strengths,
        risks=top_risks or risks,
        missing_inputs=missing_inputs,
    )

    return {
        "technical_score": total,
        "technical_grade": setup,
        "technical_bias": bias,
        "category_scores": category_scores,
        "technical_strengths": strengths,
        "technical_risks": risks,
        "top_technical_strengths": top_strengths,
        "top_technical_risks": top_risks,
        "missing_technical_inputs": missing_inputs,
        "technical_confidence": confidence,
        "technical_summary": summary,
        "technical_composite_band": blueprint.get("technical_composite_band")
        or record.get("technical_composite_band"),
        "rules_grade_research_label": blueprint.get("rules_grade_research_label")
        or SETUP_GRADE_RESEARCH_LABELS.get(setup, setup),
        "blueprint_version": blueprint.get("blueprint_version", "N2"),
        "technical_evidence": evidence,
        "technical_confidence_explanation": confidence_explanation,
        "confidence_explanation": confidence_explanation,
        # Legacy aliases for verbose console / older consumers
        "setup_type": setup_type,
        "trend_summary": trend_summary,
        "pattern_summary": pattern_summary,
        "support_resistance_summary": sr_summary,
    }


def _technical_summary(
    *,
    setup: str,
    bias: str,
    score: Optional[float],
    trend_summary: str,
    pattern_summary: str,
    discount: str,
    strengths: List[str],
    risks: List[str],
    missing_inputs: List[str],
) -> str:
    if setup == "No Trade" and score is None:
        return (
            f"Technical desk: {display_setup_grade(setup)} ({SETUP_GRADE_RESEARCH_LABELS.get(setup, setup)}); "
            f"{trend_summary} Missing OHLCV or data — blueprint not scored."
        )
    score_txt = f"{score:.0f}/100" if score is not None else "N/A"
    parts = [
        f"Technical desk: rules grade {display_setup_grade(setup)} ({score_txt} blueprint).",
        trend_summary,
        f"Discount zone {discount}.",
        pattern_summary,
    ]
    if strengths:
        parts.append(f"Strengths: {', '.join(strengths[:3])}.")
    if risks:
        parts.append(f"Risks: {'; '.join(str(r) for r in risks[:3])}.")
    if missing_inputs:
        parts.append(f"Missing: {', '.join(missing_inputs[:4])}.")
    return " ".join(p for p in parts if p)
