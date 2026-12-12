"""
Fundamentals multi-source agreement — Yahoo, Alpha Vantage, SEC context.
Does not silently override numeric data with manual notes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _pct_diff(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or b == 0:
        return None
    return abs(a - b) / abs(b) * 100


def analyze_fundamentals_sources(record: Dict[str, Any]) -> Dict[str, Any]:
    ticker = (record.get("ticker") or "").upper()
    sources = list(record.get("fundamentals_sources") or [])
    if not sources:
        ds = record.get("data_sources") or {}
        if ds.get("fundamentals"):
            sources.append(str(ds["fundamentals"]))
        else:
            sources = ["yahoo"] if record.get("company_evaluation_label") else []

    warnings: List[str] = []
    missing: List[str] = []
    if "yahoo" not in sources and "yahoo_info" not in str(sources):
        missing.append("yahoo")
    if "alpha_vantage" not in sources:
        missing.append("alpha_vantage")
    if "sec_edgar" not in sources:
        missing.append("sec_edgar")

    agreement = "Single Source"
    confidence = "Low"
    if len(sources) >= 2:
        agreement = "Mixed"
        confidence = "Medium"
    if not sources:
        agreement = "Missing"
        confidence = "Insufficient"
        warnings.append("insufficient source coverage for fundamentals")

    if record.get("quartr_summary_available") and record.get("company_evaluation_label") == "Missing Data":
        warnings.append("manual Quartr notes present but fundamentals numeric data missing — verify manually")

    primary = sources[0] if sources else "unknown"
    if "yahoo" in sources or "yahoo_info" in primary:
        primary = "yahoo"
    elif "alpha_vantage" in sources:
        primary = "alpha_vantage"

    return {
        "ticker": ticker,
        "primary_source": primary,
        "sources_available": sources,
        "missing_sources": missing,
        "agreement_status": agreement,
        "confidence_label": confidence,
        "warnings": warnings,
        "manual_verification_required": agreement in ("Conflict", "Missing", "Single Source"),
    }
