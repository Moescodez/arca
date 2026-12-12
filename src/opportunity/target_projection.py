"""
PD1C — Estimated target / invalidation projection (research-only, no invented prices).
"""

from __future__ import annotations

from typing import Any, Dict, Optional


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct_distance(from_price: float, to_price: float) -> Optional[float]:
    if not from_price or from_price <= 0:
        return None
    return round((to_price - from_price) / from_price * 100.0, 2)


def build_target_projection(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build estimated target/invalidation from validated sources only.

    Sources (priority): risk_plan levels → support/resistance → backtest context.
    Never invents a target when no valid structure exists.
    """
    rp = record.get("risk_plan") or {}
    # Prefer scan/enrichment live price over stale risk_plan snapshot.
    current = _safe_float(record.get("current_price") or record.get("last_price") or rp.get("current_price"))
    target = _safe_float(rp.get("target_price"))
    invalidation = _safe_float(rp.get("invalidation_price"))
    target_source = str(rp.get("target_source") or "missing").strip()
    target_quality = str(rp.get("target_quality") or "MISSING").strip()
    invalidation_quality = str(rp.get("invalidation_quality") or "MISSING").strip()

    backtest_edge = str(
        record.get("historical_dependability_label")
        or record.get("backtest_edge_label")
        or ""
    ).upper()

    projection_warning = ""
    projection_confidence = "Low"

    if not target:
        projection_warning = "No estimated target — structure/resistance not validated."
    elif backtest_edge == "AVOID":
        projection_warning = "Backtest AVOID — estimated target not promoted for ranking."
        target_quality = "WEAK"
    elif target_quality in ("MISSING", "WEAK"):
        projection_warning = f"Target source weak ({target_source}) — lower confidence."
        projection_confidence = "Low"
    elif target_quality in ("OK", "STRONG"):
        projection_confidence = "Medium"
    else:
        projection_confidence = "Low"

    rr = _safe_float(rp.get("risk_reward_ratio") or rp.get("estimated_rr") or rp.get("rr_ratio"))
    if rr is not None and rr < 1.5:
        projection_warning = (
            projection_warning + " Poor estimated R/R (<1.5)."
            if projection_warning
            else "Poor estimated R/R (<1.5)."
        )
        projection_confidence = "Low"

    inv_dist = _safe_float(rp.get("invalidation_distance_pct"))
    if inv_dist is not None and inv_dist > 15:
        projection_warning = (
            projection_warning + " Invalidation distance too far (>15%)."
            if projection_warning
            else "Invalidation distance too far (>15%)."
        )

    if not invalidation:
        projection_warning = (
            projection_warning + " Invalidation level missing."
            if projection_warning
            else "Invalidation level missing."
        )

    conservative = optimistic = None
    if target and current:
        dist = target - current
        if dist > 0:
            conservative = round(current + dist * 0.6, 2)
            optimistic = round(current + dist * 1.0, 2)
        elif dist < 0:
            conservative = round(current + dist * 1.0, 2)
            optimistic = round(current + dist * 0.6, 2)

    avg_fwd = _safe_float(record.get("historical_avg_forward_return"))
    if avg_fwd is not None and current and not target:
        projection_warning = "Backtest forward return available but no structure target."

    risk_plan_type = str(rp.get("risk_plan_type") or "unavailable")
    if risk_plan_type == "watchlist_only":
        projection_confidence = "Low"
        projection_warning = (
            projection_warning + " Watchlist-only risk plan — manual review required."
            if projection_warning
            else "Watchlist-only risk plan — manual review required."
        )
    elif risk_plan_type in ("diagnostic_only", "unavailable"):
        if not target:
            projection_warning = rp.get("unavailable_reason") or projection_warning

    return {
        "current_price": current,
        "target_price": target,
        "conservative_target": conservative,
        "optimistic_target": optimistic,
        "invalidation_price": invalidation,
        "target_source": target_source if target else "missing",
        "projection_confidence": projection_confidence,
        "projection_warning": projection_warning.strip(),
        "distance_to_target_pct": _pct_distance(current, target) if current and target else None,
        "invalidation_distance_pct": inv_dist,
        "estimated_RR": rr,
        "risk_plan_type": risk_plan_type,
        "risk_label": rp.get("risk_label"),
        "unavailable_reason": rp.get("unavailable_reason"),
        "target_quality": target_quality,
        "invalidation_quality": invalidation_quality,
        "backtest_edge_blocks_promotion": backtest_edge == "AVOID",
        "research_only": True,
        "not_financial_advice": True,
    }
