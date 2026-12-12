"""Validate TradingView webhook alerts against local chart watcher state."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def validate_tradingview_alert(
    alert: Dict[str, Any],
    chart_state: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Compare external TradingView alert to local chart watcher.
    Never promotes candidates — confirmation/conflict/manual review only.
    """
    ticker = str(alert.get("ticker") or "").upper()
    alert_type = str(alert.get("alert_type") or "generic_alert").lower()
    timeframes = chart_state.get("timeframes") or {}
    primary = timeframes.get(chart_state.get("primary_timeframe") or "1D") or next(iter(timeframes.values()), {})

    status = "manual_review_required"
    detail = "Unable to validate alert against local data"
    confirmed = False
    conflict = False
    stale = False

    if not primary or primary.get("status") != "ok":
        return {
            "ticker": ticker,
            "alert_type": alert_type,
            "status": "manual_review_required",
            "confirmed_by_local_data": False,
            "conflict_with_local_data": False,
            "stale": False,
            "detail": "Local chart data missing — run chart-watch first",
            "research_only": True,
        }

    ind = primary.get("indicators") or primary
    vwap = ind.get("vwap") or {}
    mom = ind.get("momentum") or {}

    if "vwap" in alert_type or "vwap" in str(alert.get("payload", {})).lower():
        above = vwap.get("price_above_vwap")
        local_kind = str(vwap.get("measurement_type") or "bar_vwap_proxy")
        if above is True:
            status, confirmed, detail = (
                "confirmed",
                True,
                f"Local aggregate-bar check: price above {local_kind}",
            )
        elif above is False:
            status, confirmed, detail = (
                "confirmed",
                True,
                f"Local aggregate-bar check: price below {local_kind}",
            )
        else:
            status, detail = "manual_review_required", "VWAP unavailable locally"

    elif "wedge" in alert_type or "wedge" in str(alert.get("payload", {})).lower():
        patterns = primary.get("patterns") or []
        wedge = [p for p in patterns if "wedge" in p.get("pattern_name", "")]
        if wedge:
            status, confirmed, detail = "confirmed", True, f"Local wedge candidate: {wedge[0].get('pattern_name')}"
        else:
            status, conflict, detail = "conflict", True, "TradingView wedge alert but no local wedge candidate"

    elif "rsi" in alert_type:
        rsi = mom.get("rsi_14")
        msg = str(alert.get("payload", {})).lower()
        if rsi is not None and "50" in msg:
            if ("above" in msg or "reclaim" in msg) and rsi >= 50:
                status, confirmed, detail = "confirmed", True, f"RSI {rsi} >= 50 locally"
            elif ("below" in msg or "lost" in msg) and rsi < 50:
                status, confirmed, detail = "confirmed", True, f"RSI {rsi} < 50 locally"
            else:
                status, conflict, detail = "conflict", True, f"RSI alert vs local RSI {rsi}"

    else:
        detail = "Generic alert logged — manual chart review recommended"

    return {
        "ticker": ticker,
        "alert_type": alert_type,
        "status": status,
        "confirmed_by_local_data": confirmed,
        "conflict_with_local_data": conflict,
        "stale": stale,
        "detail": detail,
        "used_for_promotion": False,
        "research_only": True,
    }


def validate_recent_alerts(chart_state: Dict[str, Any], alerts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    if alerts is None:
        from src.research.tradingview_alert_store import load_recent_tradingview_alerts

        alerts = load_recent_tradingview_alerts(chart_state.get("ticker"))
    return [validate_tradingview_alert(a, chart_state) for a in alerts]
