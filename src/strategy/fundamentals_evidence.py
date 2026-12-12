"""
Phase M2 — Fundamentals evidence table (13-rule blueprint explainability).

Uses M1 scorers only; does not invent missing inputs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.fundamentals_blueprint import FUNDAMENTALS_CATEGORY_KEYS, FUNDAMENTALS_CATEGORY_WEIGHTS
from src.strategy import fundamentals_analyst as fa


def _category_display(key: str) -> str:
    for cat in FUNDAMENTALS_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return str(cat["name"])
    return key.replace("_", " ").title()


def _category_weight(key: str) -> int:
    for cat in FUNDAMENTALS_CATEGORY_WEIGHTS:
        if cat["key"] == key:
            return int(cat["weight"])
    return 0


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    return f"{float(value) * 100:.1f}%"


def _fmt_cap(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    val = float(value)
    if val >= 1e12:
        return f"${val / 1e12:.2f}T"
    if val >= 1e9:
        return f"${val / 1e9:.1f}B"
    if val >= 1e6:
        return f"${val / 1e6:.0f}M"
    return f"${val:,.0f}"


def _fmt_money(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    val = float(value)
    sign = "-" if val < 0 else ""
    val = abs(val)
    if val >= 1e9:
        return f"{sign}${val / 1e9:.1f}B"
    if val >= 1e6:
        return f"{sign}${val / 1e6:.0f}M"
    return f"{sign}${val:,.0f}"


def _warn_low_score(score: Optional[float], *, extra: str = "") -> str:
    if score is None:
        return extra
    parts = []
    if score < 50:
        parts.append("Category below research threshold")
    if extra:
        parts.append(extra)
    return "; ".join(parts)


def _eval_business_quality(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    cap = fund.get("market_cap")
    if cap is None:
        return None, "market cap not available from fundamentals feed", "Missing market cap"
    score = fa._score_business_quality(fund)
    sector = fund.get("sector") or record.get("sector") or "unknown"
    evidence = f"Market cap {_fmt_cap(cap)}; sector {sector}"
    margin = fund.get("profit_margin")
    if margin is not None:
        evidence += f"; profit margin {_fmt_pct(margin)}"
    return score, evidence, _warn_low_score(score)


def _eval_revenue_growth(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    rev = fund.get("revenue_growth")
    if rev is None:
        return None, "revenue growth not reported in fundamentals feed", "Missing revenue growth"
    score = fa._score_revenue_growth(fund)
    warn = "Declining revenue" if rev < 0 else _warn_low_score(score)
    return score, f"Revenue growth {_fmt_pct(rev)} YoY", warn


def _eval_earnings_growth(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    eg = fund.get("earnings_growth")
    if eg is None:
        return None, "earnings growth not reported in fundamentals feed", "Missing earnings growth"
    score = fa._score_earnings_growth(fund)
    warn = "Negative earnings growth" if eg < 0 else _warn_low_score(score)
    return score, f"Earnings growth {_fmt_pct(eg)} YoY", warn


def _eval_profitability(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    margin = fund.get("profit_margin")
    op = fund.get("operating_margin")
    if margin is None and op is None:
        return None, "profit and operating margins unavailable", "Missing margin data"
    score = fa._score_profitability(fund)
    parts = []
    if margin is not None:
        parts.append(f"profit margin {_fmt_pct(margin)}")
    if op is not None:
        parts.append(f"operating margin {_fmt_pct(op)}")
    warn = "Negative profitability" if margin is not None and margin < 0 else _warn_low_score(score)
    return score, "; ".join(parts), warn


def _eval_fcf(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    fcf = fund.get("free_cashflow")
    if fcf is None:
        return None, "free cash flow not available", "Missing FCF"
    score = fa._score_fcf(fund)
    label = "positive" if fcf > 0 else "negative"
    warn = "Negative free cash flow" if fcf < 0 else _warn_low_score(score)
    return score, f"Free cash flow {_fmt_money(fcf)} ({label})", warn


def _eval_balance_sheet(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    cash = fund.get("total_cash")
    debt = fund.get("total_debt")
    if cash is None or debt is None:
        return None, "cash and/or total debt not available", "Missing balance sheet inputs"
    score = fa._score_balance_sheet(fund)
    ratio_txt = "cash covers debt" if debt <= 0 or cash >= debt else "cash below debt"
    warn = "Heavy debt vs cash" if debt > 0 and cash < debt * 0.5 else _warn_low_score(score)
    return score, f"Cash {_fmt_money(cash)}; debt {_fmt_money(debt)} ({ratio_txt})", warn


def _eval_valuation(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    pe = fund.get("trailing_pe")
    if pe is None or pe <= 0:
        return None, "trailing P/E not available or not meaningful", "Missing valuation input"
    score = fa._score_valuation_risk(fund)
    warn = "Elevated valuation (high P/E)" if pe > 80 else _warn_low_score(score)
    return score, f"Trailing P/E {pe:.1f} (lower risk score = richer valuation)", warn


def _eval_sector(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    sector = fund.get("sector") or record.get("sector")
    if not sector:
        return None, "sector not tagged on record or fundamentals feed", "Missing sector"
    score = fa._score_sector_strength(fund, record)
    return score, f"Sector {sector} (blueprint sector strength map)", _warn_low_score(score)


def _eval_moat(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    cap = fund.get("market_cap")
    if cap is None:
        return None, "market cap required for moat proxy — unavailable", "Missing market cap"
    score = fa._score_moat(fund)
    margin = fund.get("profit_margin")
    evidence = f"Moat proxy: cap {_fmt_cap(cap)}"
    if margin is not None:
        evidence += f"; margin {_fmt_pct(margin)}"
    return score, evidence, _warn_low_score(score, extra="Moat scored via public cap/margin proxy only")


def _eval_management(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    if not fa._document_context_available(record):
        return (
            None,
            "Catalyst Research context not on file — do not infer management quality",
            "Missing document context (management)",
        )
    tone = record.get("management_tone_label") or "Unknown"
    score = fa._score_management(record)
    source = record.get("catalyst_research_attribution") or record.get("catalyst_research_source") or ""
    ev = f"Catalyst Research management tone: {tone}"
    if source:
        ev += f" ({source})"
    return score, ev, _warn_low_score(score)


def _eval_earnings_quality(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    if not fa._document_context_available(record):
        return (
            None,
            "Catalyst Research context not on file — do not infer earnings quality",
            "Missing document context (earnings quality)",
        )
    eq = record.get("earnings_quality_label") or "Unknown"
    score = fa._score_earnings_quality(record)
    return score, f"Catalyst Research earnings quality: {eq}", _warn_low_score(score)


def _eval_catalyst(record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    raw = record.get("catalyst_score")
    if raw is None:
        return None, "catalyst_score not on scan record", "Missing catalyst score"
    score = fa._score_catalyst_support(record)
    ctype = record.get("catalyst_type") or "unknown"
    return score, f"Catalyst score {float(raw):.0f}/100; type {ctype}", _warn_low_score(score)


def _eval_risk_flags(fund: Dict[str, Any], record: Dict[str, Any]) -> Tuple[Optional[float], str, str]:
    if not fund.get("available"):
        return None, "fundamentals feed unavailable — cannot score risk flags", "Missing fundamentals"
    score = fa._score_risk_flags(fund)
    flags: List[str] = []
    if fund.get("revenue_growth") is not None and fund["revenue_growth"] < 0:
        flags.append("declining revenue")
    if fund.get("profit_margin") is not None and fund["profit_margin"] < 0:
        flags.append("negative margin")
    fcf = fund.get("free_cashflow")
    if fcf is not None and fcf < 0:
        flags.append("negative FCF")
    beta = fund.get("beta")
    if beta is not None and beta > 1.8:
        flags.append(f"high beta {beta:.1f}")
    evidence = "Risk flags desk: " + (", ".join(flags) if flags else "no major flags from available fields")
    warn = "Elevated fundamental risk flags" if score is not None and score < 50 else ""
    return score, evidence, warn


_CATEGORY_EVALUATORS = {
    "business_quality": lambda f, r: _eval_business_quality(f, r),
    "revenue_growth": lambda f, r: _eval_revenue_growth(f, r),
    "earnings_growth": lambda f, r: _eval_earnings_growth(f, r),
    "profitability_margins": lambda f, r: _eval_profitability(f, r),
    "free_cash_flow": lambda f, r: _eval_fcf(f, r),
    "balance_sheet_debt": lambda f, r: _eval_balance_sheet(f, r),
    "valuation_risk": lambda f, r: _eval_valuation(f, r),
    "sector_strength": lambda f, r: _eval_sector(f, r),
    "moat_competitive": lambda f, r: _eval_moat(f, r),
    "management_execution": lambda f, r: _eval_management(r),
    "earnings_quality": lambda f, r: _eval_earnings_quality(r),
    "catalyst_support": lambda f, r: _eval_catalyst(r),
    "risk_flags": lambda f, r: _eval_risk_flags(f, r),
}


def _evidence_row(
    key: str,
    *,
    score: Optional[float],
    evidence: str,
    warning: str,
    missing: bool,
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


def build_special_evidence_table(*, mode: str) -> List[Dict[str, Any]]:
    """ETF or missing-feed tables — all categories marked missing."""
    if mode == "etf":
        evidence = "ETF / leveraged product — operating company blueprint not applicable"
        warning = "Foundation N/A"
    else:
        evidence = "Yahoo/Alpha fundamentals unavailable — do not infer company quality"
        warning = "Missing fundamentals feed"
    rows = []
    for key in FUNDAMENTALS_CATEGORY_KEYS:
        rows.append(
            _evidence_row(
                key,
                score=None,
                evidence=evidence,
                warning=warning,
                missing=True,
            )
        )
    return rows


def build_fundamentals_evidence_table(
    record: Dict[str, Any],
    fundamentals: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Full 13-row evidence table for one company."""
    rows: List[Dict[str, Any]] = []
    for key in FUNDAMENTALS_CATEGORY_KEYS:
        evaluator = _CATEGORY_EVALUATORS[key]
        score, evidence, warning = evaluator(fundamentals, record)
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


def derive_top_fundamental_strengths(
    evidence_table: List[Dict[str, Any]],
    *,
    limit: int = 3,
    min_score: float = 65.0,
) -> List[str]:
    scored = [
        row for row in evidence_table if row.get("score") is not None and float(row["score"]) >= min_score
    ]
    scored.sort(key=lambda r: float(r["score"]), reverse=True)
    return [str(r["category"]) for r in scored[:limit]]


def derive_top_fundamental_risks(
    evidence_table: List[Dict[str, Any]],
    *,
    limit: int = 3,
    max_score: float = 50.0,
) -> List[str]:
    weak = [
        row
        for row in evidence_table
        if row.get("score") is not None and float(row["score"]) < max_score
    ]
    weak.sort(key=lambda r: float(r["score"]))
    names = [str(r["category"]) for r in weak[:limit]]
    for row in evidence_table:
        if row.get("missing_data") and row.get("warning"):
            label = f"{row['category']} (missing)"
            if label not in names and len(names) < limit:
                names.append(label)
    return names[:limit]


def derive_missing_fundamental_inputs(evidence_table: List[Dict[str, Any]]) -> List[str]:
    return [str(r["category"]) for r in evidence_table if r.get("missing_data")]


def build_confidence_explanation(
    *,
    foundation_label: str,
    confidence: str,
    coverage: float,
    missing_inputs: List[str],
    source: str,
    record: Dict[str, Any],
) -> str:
    if foundation_label == "ETF / Foundation N/A":
        return "ETF instrument — company fundamentals blueprint not applied; use sector/theme context."
    if foundation_label == "Missing Data":
        return "No Yahoo/Alpha fundamentals on file — confidence is low; do not infer business quality."

    doc_note = ""
    if not fa._document_context_available(record):
        doc_note = " Catalyst Research missing — management and earnings quality categories excluded."

    missing_txt = ""
    if missing_inputs:
        missing_txt = f" Missing inputs: {', '.join(missing_inputs[:5])}"
        if len(missing_inputs) > 5:
            missing_txt += f" (+{len(missing_inputs) - 5} more)"

    return (
        f"Confidence {confidence} — {coverage:.0%} of blueprint weight covered via {source}."
        f"{doc_note}{missing_txt}"
    ).strip()


def format_fundamentals_compact_console(record: Dict[str, Any]) -> str:
    """One-line fundamentals summary for compact console (Phase M2)."""
    fund = (record.get("analyst_reports") or {}).get("fundamentals") or {}
    foundation = (
        fund.get("foundation_label")
        or fund.get("company_label")
        or record.get("fundamentals_foundation_label")
        or record.get("company_evaluation_label")
        or "—"
    )
    letter = fund.get("letter_grade") or fund.get("fundamentals_grade") or record.get("fundamentals_letter_grade") or ""
    score = fund.get("fundamentals_score")
    if score is None:
        score = record.get("company_evaluation_score")

    if foundation in ("ETF / Foundation N/A", "Missing Data"):
        return f"Fundamentals: {foundation} | Missing: all categories"

    score_txt = f"{score:.0f}/100" if score is not None else "N/A"
    grade_txt = f"{letter} " if letter and letter != "N/A" else ""
    strengths = fund.get("top_fundamental_strengths") or []
    missing = fund.get("missing_fundamental_inputs") or []
    strength_txt = ", ".join(strengths[:3]) if strengths else "none highlighted"
    missing_txt = ", ".join(missing[:3]) if missing else "none"
    if len(missing) > 3:
        missing_txt += "…"
    return (
        f"Fundamentals: {foundation} {grade_txt}{score_txt} | "
        f"Strengths: {strength_txt} | Missing: {missing_txt}"
    )
