"""
DATAEDGE1 — Multi-source agreement scoring for prices, OHLCV, fundamentals, etc.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.data.corroborated_data import CorroboratedDataPoint, build_corroborated_point


PRICE_TOLERANCE_PCT = 1.5
PRICE_CONFLICT_PCT = 3.0
OHLCV_CLOSE_TOLERANCE_PCT = 1.0


def score_price_agreement(quotes: List[Dict[str, Any]], *, ticker: str) -> CorroboratedDataPoint:
    values: Dict[str, Any] = {}
    failed: List[str] = []
    for q in quotes:
        src = str(q.get("source") or q.get("provider") or "unknown")
        status = str(q.get("status") or "ok").upper()
        if status in ("ERROR", "KEY_MISSING", "RATE_LIMITED", "FAILED"):
            failed.append(src)
            continue
        price = q.get("price") or q.get("last") or q.get("regular_market_price")
        if price is not None:
            values[src] = price
        else:
            failed.append(src)
    return build_corroborated_point(
        field_name="current_price",
        ticker=ticker,
        source_values=values,
        failed_sources=failed,
        tolerance_pct=PRICE_TOLERANCE_PCT,
        conflict_pct=PRICE_CONFLICT_PCT,
        critical_for_hc=True,
    )


def score_ohlcv_agreement(
    closes: Dict[str, float],
    *,
    ticker: str,
    stale_sources: Optional[List[str]] = None,
) -> CorroboratedDataPoint:
    return build_corroborated_point(
        field_name="ohlcv_close",
        ticker=ticker,
        source_values=closes,
        stale_sources=stale_sources or [],
        tolerance_pct=OHLCV_CLOSE_TOLERANCE_PCT,
        conflict_pct=2.5,
        critical_for_hc=True,
    )


def score_fundamentals_agreement(
    field_name: str,
    values: Dict[str, Any],
    *,
    ticker: str,
    failed_sources: Optional[List[str]] = None,
    critical: bool = False,
) -> CorroboratedDataPoint:
    return build_corroborated_point(
        field_name=field_name,
        ticker=ticker,
        source_values=values,
        failed_sources=failed_sources or [],
        tolerance_pct=5.0,
        conflict_pct=12.0,
        critical_for_hc=critical,
    )


def build_source_agreement_report(
    record: Dict[str, Any],
    *,
    corroborated_points: Optional[List[CorroboratedDataPoint]] = None,
) -> Dict[str, Any]:
    """Aggregate agreement across corroborated points for one ticker."""
    points = corroborated_points or []
    ticker = str(record.get("ticker") or "").upper()

    critical_single: List[str] = []
    conflicting: List[str] = []
    missing: List[str] = []
    explanations: List[str] = []

    for pt in points:
        if pt.agreement_status == "Conflict":
            conflicting.append(pt.field_name)
            explanations.append(f"{pt.field_name}: {pt.warning or pt.selected_reason}")
        elif pt.agreement_status == "Single Source":
            critical_single.append(pt.field_name)
            explanations.append(f"{pt.field_name}: Single Source")
        elif pt.agreement_status == "Missing":
            missing.append(pt.field_name)

    if conflicting:
        status = "Conflict"
        score = 25.0
    elif missing and not points:
        status = "Missing"
        score = 0.0
    elif critical_single and not any(p.agreement_status == "Confirmed" for p in points):
        status = "Single Source"
        score = 45.0
    elif any(p.agreement_status == "Confirmed" for p in points):
        status = "Confirmed" if not critical_single else "Minor Difference"
        score = 80.0 if status == "Confirmed" else 65.0
    else:
        status = str(record.get("source_agreement_status") or "Single Source")
        score = float(record.get("source_confidence_score") or 50.0)

    manual = bool(conflicting or status in ("Missing", "Conflict") or critical_single)

    return {
        "ticker": ticker,
        "source_confidence_score": round(score, 1),
        "source_agreement_status": status,
        "source_agreement_explanation": "; ".join(explanations[:6]) or record.get("source_agreement_explanation") or "",
        "critical_single_source_fields": critical_single,
        "conflicting_fields": conflicting,
        "missing_fields": missing,
        "manual_review_required": manual,
        "corroborated_points": [p.to_dict() for p in points],
    }


def agreement_from_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """Lightweight agreement summary from existing record fields."""
    points: List[CorroboratedDataPoint] = []
    price = record.get("current_price") or record.get("last_price")
    if price is not None:
        src = str(record.get("price_source") or record.get("ohlcv_source") or "yahoo")
        points.append(
            build_corroborated_point(
                field_name="current_price",
                ticker=str(record.get("ticker") or ""),
                source_values={src: price},
                critical_for_hc=True,
            )
        )
    quote_agreement = record.get("quote_source_agreement") or record.get("source_agreement_status")
    if quote_agreement and not points:
        return {
            "ticker": record.get("ticker"),
            "source_confidence_score": record.get("source_confidence_score"),
            "source_agreement_status": quote_agreement,
            "source_agreement_explanation": record.get("source_agreement_explanation") or "",
            "critical_single_source_fields": list(record.get("critical_single_source_fields") or []),
            "conflicting_fields": list(record.get("conflicting_fields") or []),
            "missing_fields": list(record.get("missing_fields") or []),
            "manual_review_required": quote_agreement in ("Conflict", "Missing", "Single Source"),
            "corroborated_points": [],
        }
    return build_source_agreement_report(record, corroborated_points=points)
