"""
Phase N2 — Technical evidence display and export helpers.

Uses N1 category evaluators in technical_analyst — no new indicators or weights.
"""

from __future__ import annotations

from typing import Any, Dict, List

from configs.technical_blueprint import SETUP_GRADE_RESEARCH_LABELS

# Short labels for compact console
TECHNICAL_CATEGORY_SHORT: Dict[str, str] = {
    "Trend Structure": "Trend",
    "Market Phase": "Phase",
    "Price Action": "Price Action",
    "Pattern Quality": "Patterns",
    "Volume Confirmation": "Volume",
    "Support / Resistance Quality": "S/R",
    "Risk / Invalidation Quality": "Invalidation",
    "R/R Quality": "R/R",
    "Timeframe Alignment": "Timeframes",
    "Backtest Dependability": "Backtest",
    "False Breakout Risk": "False BO",
    "Discount / Extension Context": "Discount",
    "Data Quality": "Data",
}


def short_category_name(display_name: str) -> str:
    return TECHNICAL_CATEGORY_SHORT.get(display_name, display_name)


def compact_strength_names(strengths: List[str], *, limit: int = 3) -> List[str]:
    return [short_category_name(s) for s in strengths[:limit]]


def compact_risk_labels(risks: List[str], *, limit: int = 4) -> List[str]:
    """Map full risk strings to short console phrases."""
    out: List[str] = []
    for risk in risks:
        r = str(risk).lower()
        if "volume" in r and ("weak" in r or "not confirmed" in r or "no" in r):
            if "volume weak" not in out:
                out.append("volume weak")
        elif "r/r" in r or "risk/reward" in r:
            if "R/R weak" not in out:
                out.append("R/R weak")
        elif "avoid" in r and "backtest" in r:
            if "backtest AVOID" not in out:
                out.append("backtest AVOID")
        elif "false breakout" in r:
            if "false breakout risk" not in out:
                out.append("false breakout risk")
        elif "counter-trend" in r:
            if "counter-trend" not in out:
                out.append("counter-trend")
        elif " weak (" in risk:
            name = risk.split(" weak (")[0].strip()
            short = short_category_name(name)
            label = f"{short} weak"
            if label not in out:
                out.append(label)
        elif "missing" in r.lower() and "review technical" not in r.lower():
            if "inputs missing" not in out:
                out.append("inputs missing")
        elif len(out) < limit:
            short = risk[:40] if len(risk) > 40 else risk
            if short not in out:
                out.append(short)
        if len(out) >= limit:
            break
    return out[:limit]


def format_technical_compact_console(record: Dict[str, Any]) -> str:
    """
    One-line technical summary for compact console (Phase N2).

    Example:
    Technical: B | Bias LONG | Strengths: Trend, R/R | Risks: volume weak
    """
    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    grade = tech.get("technical_grade") or record.get("setup_label") or "?"
    if grade == "No Trade":
        grade = SETUP_GRADE_RESEARCH_LABELS.get("No Trade", "Weak Evidence")

    bias_raw = str(tech.get("technical_bias") or record.get("trade_bias") or "watch").lower()
    bias_map = {
        "long": "LONG",
        "short": "SHORT",
        "watch": "WATCH",
        "neutral": "NEUTRAL",
    }
    bias = bias_map.get(bias_raw, bias_raw.upper())

    if record.get("data_status") == "BAD_DATA" or (
        (record.get("data_sources") or {}).get("market_data") == "missing"
    ):
        return f"Technical: missing OHLCV | Bias {bias} | Strengths: none | Risks: data missing"

    strengths = tech.get("top_technical_strengths") or tech.get("technical_strengths") or []
    risks = tech.get("top_technical_risks") or compact_risk_labels(
        tech.get("technical_risks") or []
    )
    strength_txt = ", ".join(strengths[:3]) if strengths else "none highlighted"
    risk_txt = ", ".join(risks[:4]) if risks else "none flagged"
    missing = tech.get("missing_technical_inputs") or []
    if missing and len(missing) <= 3:
        risk_txt = f"{risk_txt}; missing {', '.join(short_category_name(m) for m in missing[:3])}"

    return (
        f"Technical: {grade} | Bias {bias} | "
        f"Strengths: {strength_txt} | Risks: {risk_txt}"
    )
