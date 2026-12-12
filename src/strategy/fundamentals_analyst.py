"""
Phase M1 — Fundamentals Analyst blueprint scoring (locked 13-category rubric).

Uses existing Yahoo/Alpha Vantage fields and scan-record catalyst/Quartr flags only.
Never invents missing financial data.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.company_evaluation import SECTOR_QUALITY
from configs.fundamentals_blueprint import (
    CONFIDENCE_THRESHOLDS,
    FOUNDATION_LABEL_BANDS,
    FUNDAMENTALS_CATEGORY_KEYS,
    FUNDAMENTALS_CATEGORY_WEIGHTS,
    LEGACY_COMPANY_LABEL_ALIAS,
    SPECIAL_FOUNDATION_LABELS,
)
from src.strategy.company_evaluation import is_etf_instrument


def _clamp(score: float) -> float:
    return round(max(0.0, min(100.0, score)), 2)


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


def _weight_map() -> Dict[str, int]:
    return {str(c["key"]): int(c["weight"]) for c in FUNDAMENTALS_CATEGORY_WEIGHTS}


def _score_business_quality(fund: Dict[str, Any]) -> Optional[float]:
    cap = fund.get("market_cap")
    if cap is None:
        return None
    score = 40.0
    if cap >= 200e9:
        score += 35.0
    elif cap >= 50e9:
        score += 28.0
    elif cap >= 10e9:
        score += 20.0
    elif cap >= 2e9:
        score += 12.0
    else:
        score += 5.0
        if cap < 500e6:
            score -= 10.0
    return _clamp(score)


def _score_revenue_growth(fund: Dict[str, Any]) -> Optional[float]:
    rev = fund.get("revenue_growth")
    if rev is None:
        return None
    if rev >= 0.25:
        return 95.0
    if rev >= 0.10:
        return 78.0
    if rev >= 0.03:
        return 62.0
    if rev >= 0:
        return 48.0
    return 25.0


def _score_earnings_growth(fund: Dict[str, Any]) -> Optional[float]:
    eg = fund.get("earnings_growth")
    if eg is None:
        return None
    if eg >= 0.20:
        return 92.0
    if eg >= 0.05:
        return 72.0
    if eg >= 0:
        return 55.0
    return 28.0


def _score_profitability(fund: Dict[str, Any]) -> Optional[float]:
    margin = fund.get("profit_margin")
    op = fund.get("operating_margin")
    if margin is None and op is None:
        return None
    score = 50.0
    if margin is not None:
        if margin >= 0.20:
            score += 30.0
        elif margin >= 0.10:
            score += 18.0
        elif margin >= 0.03:
            score += 8.0
        elif margin < 0:
            score -= 25.0
    if op is not None and op < 0:
        score -= 12.0
    return _clamp(score)


def _score_fcf(fund: Dict[str, Any]) -> Optional[float]:
    fcf = fund.get("free_cashflow")
    if fcf is None:
        return None
    return 85.0 if fcf > 0 else 30.0


def _score_balance_sheet(fund: Dict[str, Any]) -> Optional[float]:
    cash = fund.get("total_cash")
    debt = fund.get("total_debt")
    if cash is None or debt is None:
        return None
    if debt <= 0:
        return 80.0
    if cash >= debt:
        return 90.0
    if cash >= debt * 0.5:
        return 65.0
    return 35.0


def _score_valuation_risk(fund: Dict[str, Any]) -> Optional[float]:
    """Higher score = lower valuation risk."""
    pe = fund.get("trailing_pe")
    if pe is None or pe <= 0:
        return None
    if pe <= 25:
        return 85.0
    if pe <= 45:
        return 70.0
    if pe <= 80:
        return 50.0
    return 30.0


def _score_sector_strength(fund: Dict[str, Any], record: Dict[str, Any]) -> Optional[float]:
    sector = fund.get("sector") or record.get("sector")
    if not sector:
        return None
    base = float(SECTOR_QUALITY.get(str(sector), 4.0))
    return _clamp(40.0 + base * 4.0)


def _score_moat(fund: Dict[str, Any]) -> Optional[float]:
    cap = fund.get("market_cap")
    margin = fund.get("profit_margin")
    if cap is None:
        return None
    score = 45.0
    if cap >= 50e9:
        score += 25.0
    elif cap >= 10e9:
        score += 15.0
    elif cap >= 2e9:
        score += 8.0
    if margin is not None and margin >= 0.15:
        score += 15.0
    elif margin is not None and margin >= 0.05:
        score += 6.0
    return _clamp(score)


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


def _score_management(record: Dict[str, Any]) -> Optional[float]:
    if not _document_context_available(record):
        return None
    tone = str(record.get("management_tone_label") or "").lower()
    if tone in ("bullish",) or "positive" in tone or "constructive" in tone:
        return 78.0
    if tone in ("neutral",):
        return 58.0
    if tone in ("defensive",):
        return 42.0
    if tone in ("concerning",) or "negative" in tone or "cautious" in tone:
        return 35.0
    if tone == "unknown":
        return None
    return 55.0


def _score_earnings_quality(record: Dict[str, Any]) -> Optional[float]:
    if not _document_context_available(record):
        return None
    eq = str(record.get("earnings_quality_label") or "").lower()
    if "high" in eq or "strong" in eq:
        return 82.0
    if "mixed" in eq or "neutral" in eq:
        return 55.0
    if "low" in eq or "weak" in eq:
        return 32.0
    if eq == "unknown":
        return None
    return 50.0


def _score_catalyst_support(record: Dict[str, Any]) -> Optional[float]:
    raw = record.get("catalyst_score")
    if raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return _clamp(val)


def _score_risk_flags(fund: Dict[str, Any]) -> Optional[float]:
    """Higher score = fewer risk flags (inverse risk)."""
    if not fund.get("available"):
        return None
    penalty = 0.0
    rev = fund.get("revenue_growth")
    if rev is not None and rev < 0:
        penalty += 22.0
    margin = fund.get("profit_margin")
    if margin is not None and margin < 0:
        penalty += 20.0
    cash = fund.get("total_cash")
    debt = fund.get("total_debt")
    if cash is not None and debt is not None and debt > cash * 1.5 and debt > 1e9:
        penalty += 18.0
    fcf = fund.get("free_cashflow")
    if fcf is not None and fcf < 0:
        penalty += 12.0
    beta = fund.get("beta")
    if beta is not None and beta > 1.8:
        penalty += 8.0
    avg_vol = fund.get("average_volume")
    if avg_vol is not None and avg_vol < 300_000:
        penalty += 8.0
    return _clamp(100.0 - penalty)


_CATEGORY_SCORERS = {
    "business_quality": lambda f, r: _score_business_quality(f),
    "revenue_growth": lambda f, r: _score_revenue_growth(f),
    "earnings_growth": lambda f, r: _score_earnings_growth(f),
    "profitability_margins": lambda f, r: _score_profitability(f),
    "free_cash_flow": lambda f, r: _score_fcf(f),
    "balance_sheet_debt": lambda f, r: _score_balance_sheet(f),
    "valuation_risk": lambda f, r: _score_valuation_risk(f),
    "sector_strength": lambda f, r: _score_sector_strength(f, r),
    "moat_competitive": lambda f, r: _score_moat(f),
    "management_execution": lambda f, r: _score_management(r),
    "earnings_quality": lambda f, r: _score_earnings_quality(r),
    "catalyst_support": lambda f, r: _score_catalyst_support(r),
    "risk_flags": lambda f, r: _score_risk_flags(f),
}


def score_fundamentals_categories(
    record: Dict[str, Any],
    fundamentals: Dict[str, Any],
) -> Tuple[Dict[str, Optional[float]], List[str]]:
    """Return per-category 0–100 scores and list of missing category keys."""
    scores, missing, _table = score_fundamentals_categories_with_evidence(record, fundamentals)
    return scores, missing


def score_fundamentals_categories_with_evidence(
    record: Dict[str, Any],
    fundamentals: Dict[str, Any],
) -> Tuple[Dict[str, Optional[float]], List[str], List[Dict[str, Any]]]:
    """Scores, missing keys, and M2 evidence table (13 rows)."""
    from src.strategy.fundamentals_evidence import build_fundamentals_evidence_table

    table = build_fundamentals_evidence_table(record, fundamentals)
    category_scores: Dict[str, Optional[float]] = {}
    missing: List[str] = []
    for row in table:
        key = str(row["category_key"])
        category_scores[key] = row.get("score")
        if row.get("missing_data"):
            missing.append(key)
    return category_scores, missing, table


def compute_blueprint_total(category_scores: Dict[str, Optional[float]]) -> Tuple[Optional[float], float]:
    """Weighted total over available categories; returns (total, coverage_ratio 0–1)."""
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


def resolve_foundation_label(
    total: Optional[float],
    *,
    special: Optional[str] = None,
) -> Tuple[str, str]:
    if special == "etf":
        return SPECIAL_FOUNDATION_LABELS["etf"]
    if special == "missing":
        return SPECIAL_FOUNDATION_LABELS["missing"]
    if total is None:
        return SPECIAL_FOUNDATION_LABELS["missing"]
    for threshold, foundation, letter in FOUNDATION_LABEL_BANDS:
        if total >= threshold:
            return foundation, letter
    return "Avoid / Broken Story", "F"


def resolve_confidence_label(coverage: float, missing: List[str]) -> str:
    if coverage >= CONFIDENCE_THRESHOLDS["high"]:
        return "high"
    if coverage >= CONFIDENCE_THRESHOLDS["medium"]:
        return "medium"
    if missing:
        return "low"
    return "low"


def legacy_company_label(foundation_label: str) -> str:
    return LEGACY_COMPANY_LABEL_ALIAS.get(foundation_label, foundation_label)


def build_strengths_risks(
    category_scores: Dict[str, Optional[float]],
    missing: List[str],
    fund: Dict[str, Any],
    record: Dict[str, Any],
    foundation_label: str,
) -> Tuple[List[str], List[str]]:
    weights = _weight_map()
    strengths: List[str] = []
    risks: List[str] = []

    ranked = sorted(
        ((k, category_scores[k]) for k in FUNDAMENTALS_CATEGORY_KEYS if category_scores.get(k) is not None),
        key=lambda x: float(x[1]),
        reverse=True,
    )
    for key, score in ranked[:3]:
        if score >= 65:
            name = next(c["name"] for c in FUNDAMENTALS_CATEGORY_WEIGHTS if c["key"] == key)
            strengths.append(f"{name} {score:.0f}/100")

    for key, score in ranked[-3:]:
        if score < 50:
            name = next(c["name"] for c in FUNDAMENTALS_CATEGORY_WEIGHTS if c["key"] == key)
            risks.append(f"{name} weak ({score:.0f}/100)")

    for w in record.get("company_warnings") or []:
        if w not in risks:
            risks.append(str(w))

    if missing:
        risks.append(f"Incomplete blueprint ({len(missing)} categories missing data)")

    if foundation_label in ("Avoid / Broken Story", "Weak Foundation"):
        risks.append(f"Foundation label: {foundation_label}")

    if not strengths:
        strengths = ["no category scored above research threshold"]
    if not risks:
        risks = ["review risk flags and missing categories"]

    return strengths[:6], risks[:8]


def apply_fundamentals_blueprint(
    record: Dict[str, Any],
    fundamentals: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Apply M1 blueprint to a scan record.

    Returns fields to merge onto the record (company_evaluation_* + fundamentals_blueprint).
    """
    ticker = str(record.get("ticker") or "").upper()

    if fundamentals.get("is_etf") or is_etf_instrument(ticker, record):
        foundation, letter = resolve_foundation_label(None, special="etf")
        record = {
            **record,
            "company_warnings": [
                "ETF / leveraged product — evaluate sector/theme context, not operating company fundamentals",
            ],
        }
        from src.strategy.fundamentals_evidence import build_special_evidence_table

        evidence_table = build_special_evidence_table(mode="etf")
        return _blueprint_result(
            record,
            fundamentals,
            foundation_label=foundation,
            letter_grade=letter,
            total=None,
            category_scores={k: None for k in FUNDAMENTALS_CATEGORY_KEYS},
            missing=list(FUNDAMENTALS_CATEGORY_KEYS),
            coverage=0.0,
            confidence="etf_not_applicable",
            evidence_table=evidence_table,
        )

    if not fundamentals.get("available"):
        foundation, letter = resolve_foundation_label(None, special="missing")
        from src.strategy.fundamentals_evidence import build_special_evidence_table

        evidence_table = build_special_evidence_table(mode="missing")
        return _blueprint_result(
            record,
            fundamentals,
            foundation_label=foundation,
            letter_grade=letter,
            total=None,
            category_scores={k: None for k in FUNDAMENTALS_CATEGORY_KEYS},
            missing=list(FUNDAMENTALS_CATEGORY_KEYS),
            coverage=0.0,
            confidence="missing",
            evidence_table=evidence_table,
        )

    category_scores, missing, evidence_table = score_fundamentals_categories_with_evidence(
        record, fundamentals
    )
    total, coverage = compute_blueprint_total(category_scores)
    foundation, letter = resolve_foundation_label(total)

    legacy_label = legacy_company_label(foundation)
    strengths, risks = build_strengths_risks(
        category_scores, missing, fundamentals, record, foundation
    )
    conf = resolve_confidence_label(coverage, missing)

    business = _pillar_from_categories(
        category_scores,
        ("business_quality", "moat_competitive", "sector_strength", "profitability_margins"),
    )
    growth = _pillar_from_categories(
        category_scores,
        ("revenue_growth", "earnings_growth", "catalyst_support"),
    )
    fin_risk = _financial_risk_from_flags(category_scores.get("risk_flags"), fundamentals)

    warnings = list(record.get("company_warnings") or [])
    if fin_risk is not None and fin_risk >= 60:
        warnings.append("Elevated financial risk — debt, margins, or declining revenue")
    if business is not None and business < 40:
        warnings.append("Weak business quality vs peers — verify before sizing")
    if growth is not None and growth < 35:
        warnings.append("Weak growth story — move may be technical/hype only")
    if missing:
        warnings.append(
            f"Fundamentals blueprint incomplete ({len(missing)} categories missing) — reduced confidence"
        )

    return _blueprint_result(
        record,
        fundamentals,
        foundation_label=foundation,
        letter_grade=letter,
        total=total,
        category_scores=category_scores,
        missing=missing,
        coverage=coverage,
        confidence=conf,
        strengths=strengths,
        risks=risks,
        legacy_label=legacy_label,
        business_quality_score=business,
        growth_story_score=growth,
        financial_risk_score=fin_risk,
        company_warnings=warnings,
        evidence_table=evidence_table,
    )


def _pillar_from_categories(
    scores: Dict[str, Optional[float]],
    keys: Tuple[str, ...],
) -> Optional[float]:
    vals = [scores[k] for k in keys if scores.get(k) is not None]
    if not vals:
        return None
    return _clamp(sum(vals) / len(vals))


def _financial_risk_from_flags(
    risk_flags_score: Optional[float],
    fund: Dict[str, Any],
) -> Optional[float]:
    if risk_flags_score is None:
        return None
    return _clamp(100.0 - float(risk_flags_score))


def _blueprint_result(
    record: Dict[str, Any],
    fundamentals: Dict[str, Any],
    *,
    foundation_label: str,
    letter_grade: str,
    total: Optional[float],
    category_scores: Dict[str, Optional[float]],
    missing: List[str],
    coverage: float,
    confidence: str,
    strengths: Optional[List[str]] = None,
    risks: Optional[List[str]] = None,
    legacy_label: Optional[str] = None,
    business_quality_score: Optional[float] = None,
    growth_story_score: Optional[float] = None,
    financial_risk_score: Optional[float] = None,
    company_warnings: Optional[List[str]] = None,
    evidence_table: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    from src.strategy.company_evaluation import _fundamentals_source_label, _score_market_behavior
    from src.strategy.fundamentals_evidence import (
        build_confidence_explanation,
        derive_missing_fundamental_inputs,
        derive_top_fundamental_risks,
        derive_top_fundamental_strengths,
    )

    legacy = legacy_label or foundation_label
    market = _score_market_behavior(record)
    src_label = _fundamentals_source_label(fundamentals) if fundamentals.get("available") else confidence

    evidence_table = evidence_table or []
    top_strengths = derive_top_fundamental_strengths(evidence_table)
    top_risks = derive_top_fundamental_risks(evidence_table)
    missing_inputs = derive_missing_fundamental_inputs(evidence_table)
    confidence_explanation = build_confidence_explanation(
        foundation_label=foundation_label,
        confidence=confidence,
        coverage=coverage,
        missing_inputs=missing_inputs,
        source=src_label,
        record=record,
    )

    blueprint = {
        "blueprint_version": "M2",
        "category_scores": category_scores,
        "missing_data": missing,
        "coverage_ratio": round(coverage, 3),
        "letter_grade": letter_grade,
        "foundation_label": foundation_label,
        "fundamentals_score": total,
        "fundamentals_grade": letter_grade,
        "company_label": foundation_label,
        "fundamentals_evidence": evidence_table,
        "top_fundamental_strengths": top_strengths,
        "top_fundamental_risks": top_risks,
        "missing_fundamental_inputs": missing_inputs,
        "confidence_explanation": confidence_explanation,
    }

    snapshot = _fundamentals_snapshot(fundamentals) if fundamentals.get("available") else None

    updates: Dict[str, Any] = {
        "company_evaluation_score": total,
        "company_score": total,
        "company_evaluation_label": legacy,
        "fundamentals_blueprint": blueprint,
        "fundamentals_snapshot": snapshot,
        "fundamentals_letter_grade": letter_grade,
        "fundamentals_foundation_label": foundation_label,
        "business_quality_score": business_quality_score,
        "growth_story_score": growth_story_score,
        "financial_risk_score": financial_risk_score,
        "market_behavior_score": market,
        "company_warnings": company_warnings or [],
        "company_fundamentals_source": src_label,
    }

    if foundation_label == "ETF / Foundation N/A":
        updates.update(
            {
                "company_evaluation_score": None,
                "company_score": None,
                "company_evaluation_label": "ETF / Foundation N/A",
                "business_quality_score": None,
                "growth_story_score": None,
                "financial_risk_score": None,
                "company_sector_context": record.get("sector") or fundamentals.get("sector") or "Unknown",
            }
        )
    elif foundation_label == "Missing Data":
        updates["company_evaluation_label"] = "Missing Data"

    updates["_fundamentals_strengths"] = strengths or []
    updates["_fundamentals_risks"] = risks or []
    updates["_fundamentals_evidence"] = evidence_table
    updates["_top_fundamental_strengths"] = top_strengths
    updates["_top_fundamental_risks"] = top_risks
    updates["_missing_fundamental_inputs"] = missing_inputs
    updates["_confidence_explanation"] = confidence_explanation
    return updates


def _evidence_rows_from_category_scores(
    category_scores: Dict[str, Optional[float]],
    missing_data: List[str],
) -> List[Dict[str, Any]]:
    from src.strategy.fundamentals_evidence import _category_display, _category_weight, _evidence_row

    rows: List[Dict[str, Any]] = []
    for key in FUNDAMENTALS_CATEGORY_KEYS:
        score = category_scores.get(key)
        missing = key in missing_data or score is None
        rows.append(
            _evidence_row(
                key,
                score=score,
                evidence="Blueprint score on record (fundamentals snapshot not attached)",
                warning="" if not missing else "Missing inputs for this category",
                missing=missing,
            )
        )
    return rows


def _fundamentals_snapshot(fundamentals: Dict[str, Any]) -> Dict[str, Any]:
    keys = (
        "available",
        "ticker",
        "sector",
        "market_cap",
        "profit_margin",
        "operating_margin",
        "revenue_growth",
        "earnings_growth",
        "total_cash",
        "total_debt",
        "free_cashflow",
        "trailing_pe",
        "beta",
        "average_volume",
        "fundamentals_sources",
        "is_etf",
    )
    return {k: fundamentals.get(k) for k in keys}


def refresh_fundamentals_after_quartr(record: Dict[str, Any]) -> Dict[str, Any]:
    """Backward-compatible alias — re-apply blueprint after catalyst research enrich."""
    return refresh_fundamentals_after_catalyst_research(record)


def refresh_fundamentals_after_catalyst_research(record: Dict[str, Any]) -> Dict[str, Any]:
    """Re-apply blueprint when catalyst research fields arrive after initial company enrich."""
    snap = record.get("fundamentals_snapshot")
    if not snap or not snap.get("available"):
        return {}
    updates = apply_fundamentals_blueprint(record, snap)
    updates.pop("_fundamentals_strengths", None)
    updates.pop("_fundamentals_risks", None)
    return updates


def build_fundamentals_analyst_report(record: Dict[str, Any]) -> Dict[str, Any]:
    """Build analyst_reports.fundamentals desk payload (Phase M1 + M2 evidence)."""
    foundation = record.get("fundamentals_foundation_label") or record.get("company_evaluation_label") or "Missing Data"
    letter = record.get("fundamentals_letter_grade") or "N/A"
    score = record.get("company_evaluation_score")
    if score is None:
        score = record.get("company_score")

    blueprint = record.get("fundamentals_blueprint") or {}
    category_scores = blueprint.get("category_scores") or {}
    missing_data = blueprint.get("missing_data") or []
    evidence = (
        blueprint.get("fundamentals_evidence")
        or record.get("_fundamentals_evidence")
        or []
    )
    if not evidence:
        from src.strategy.fundamentals_evidence import (
            build_fundamentals_evidence_table,
            build_special_evidence_table,
        )

        snap = record.get("fundamentals_snapshot") or {}
        if foundation == "ETF / Foundation N/A":
            evidence = build_special_evidence_table(mode="etf")
        elif foundation == "Missing Data" and not snap.get("available"):
            evidence = build_special_evidence_table(mode="missing")
        elif snap.get("available"):
            evidence = build_fundamentals_evidence_table(record, snap)
        elif category_scores:
            evidence = _evidence_rows_from_category_scores(category_scores, missing_data)
    top_strengths = (
        blueprint.get("top_fundamental_strengths")
        or record.get("_top_fundamental_strengths")
        or []
    )
    top_risks = (
        blueprint.get("top_fundamental_risks")
        or record.get("_top_fundamental_risks")
        or []
    )
    missing_inputs = (
        blueprint.get("missing_fundamental_inputs")
        or record.get("_missing_fundamental_inputs")
        or []
    )
    confidence_explanation = (
        blueprint.get("confidence_explanation")
        or record.get("_confidence_explanation")
        or ""
    )
    strengths = record.get("_fundamentals_strengths") or []
    risks = record.get("_fundamentals_risks") or list(record.get("company_warnings") or [])

    integrations = record.get("data_integrations") or {}
    confidence = (
        record.get("company_fundamentals_source")
        or integrations.get("fundamentals")
        or (record.get("data_sources") or {}).get("fundamentals")
        or "missing"
    )
    cov = blueprint.get("coverage_ratio")
    if cov is not None:
        confidence = f"{confidence}|coverage={cov:.0%}"

    quartr_bit = ""
    if _document_context_available(record):
        source = "Manual Quartr override" if record.get("quartr_summary_available") else (
            record.get("catalyst_research_attribution") or "Catalyst Research"
        )
        quartr_bit = (
            f" {source}: {record.get('management_tone_label', 'Unknown')} / "
            f"{record.get('earnings_quality_label', 'Unknown')}."
        )

    summary = _fundamentals_summary(
        foundation_label=foundation,
        letter_grade=letter,
        score=score,
        strengths=strengths,
        risks=risks,
        missing_data=missing_data,
        quartr_bit=quartr_bit,
        top_strengths=top_strengths,
        missing_inputs=missing_inputs,
    )

    return {
        "fundamentals_score": score,
        "fundamentals_grade": letter,
        "company_label": foundation,
        "category_scores": category_scores,
        "strengths": strengths,
        "risks": risks,
        "missing_data": missing_data,
        "fundamentals_confidence": confidence,
        "fundamentals_summary": summary,
        "fundamentals_evidence": evidence,
        "top_fundamental_strengths": top_strengths,
        "top_fundamental_risks": top_risks,
        "missing_fundamental_inputs": missing_inputs,
        "confidence_explanation": confidence_explanation,
        "company_strengths": strengths,
        "company_risks": risks,
        "foundation_label": foundation,
        "letter_grade": letter,
        "blueprint_version": blueprint.get("blueprint_version", "M2"),
    }


def _fundamentals_summary(
    *,
    foundation_label: str,
    letter_grade: str,
    score: Optional[float],
    strengths: List[str],
    risks: List[str],
    missing_data: List[str],
    quartr_bit: str,
    top_strengths: Optional[List[str]] = None,
    missing_inputs: Optional[List[str]] = None,
) -> str:
    if foundation_label in ("Missing Data", "ETF / Foundation N/A"):
        return f"Fundamentals desk: {foundation_label} ({letter_grade}) — verify sector/theme context manually.{quartr_bit}"

    score_txt = f"{score:.0f}/100" if score is not None else "score N/A"
    parts = [
        f"Fundamentals desk: {foundation_label} ({letter_grade}, {score_txt} blueprint).",
    ]
    if top_strengths:
        parts.append(f"Top strengths: {', '.join(top_strengths[:3])}.")
    if missing_inputs:
        parts.append(f"Missing inputs: {', '.join(missing_inputs[:4])}"
                     + ("…" if len(missing_inputs) > 4 else "") + ".")
    elif missing_data:
        parts.append(f"Missing categories: {', '.join(missing_data[:4])}"
                     + ("…" if len(missing_data) > 4 else "") + ".")
    if strengths:
        parts.append(f"Strengths: {'; '.join(strengths[:3])}.")
    if risks:
        parts.append(f"Risks: {'; '.join(str(r) for r in risks[:3])}.")
    if quartr_bit.strip():
        parts.append(quartr_bit.strip())
    return " ".join(parts)
