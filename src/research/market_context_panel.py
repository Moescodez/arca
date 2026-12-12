"""FIX-READINESS1 — Normalize market context for dashboard and reports."""

from __future__ import annotations

from typing import Any, Dict, Optional

VALID_TRENDS = frozenset({"bullish", "bearish", "neutral", "insufficient_data", "missing", "stale"})


def _normalize_trend(raw: Any, *, field: str, cache_exists: bool) -> Dict[str, Any]:
    from src.utils.market_session import get_market_session

    session = get_market_session()
    val = str(raw or "").strip().lower()
    if val in ("bullish", "bearish", "neutral"):
        status = "ok"
        explanation = f"{field} trend from 20-EMA vs last close."
        if session.uses_last_close:
            explanation += f" ({session.label})"
        return {
            "label": val,
            "status": status,
            "explanation": explanation,
            "next_command": None,
        }
    if val == "insufficient_data":
        return {
            "label": "insufficient_data",
            "status": "warning",
            "explanation": f"{field}: fewer than 20 daily bars in OHLCV cache.",
            "next_command": "python main.py refresh-market-context --safe",
        }
    if val == "missing":
        return {
            "label": "missing",
            "status": "missing",
            "explanation": f"{field}: no OHLCV close in cache — benchmark not refreshed.",
            "next_command": "python main.py refresh-market-context --safe",
        }
    if val == "stale":
        if session.uses_last_close and cache_exists:
            return {
                "label": val,
                "status": "ok",
                "explanation": f"{field}: cache from last session — market closed ({session.phase.value}).",
                "next_command": None,
            }
        return {
            "label": "stale",
            "status": "stale",
            "explanation": f"{field}: cache exists but data is stale.",
            "next_command": "python main.py refresh-market-context --safe",
        }
    if val == "unknown" or not val:
        if not cache_exists:
            return {
                "label": "missing",
                "status": "missing",
                "explanation": f"{field}: market context cache not found.",
                "next_command": "python main.py refresh-market-context --safe",
            }
        return {
            "label": "missing",
            "status": "missing",
            "explanation": f"{field}: trend could not be computed (OHLCV load failed).",
            "next_command": "python main.py refresh-market-context --safe",
        }
    return {
        "label": val,
        "status": "warning",
        "explanation": f"{field}: unexpected trend value '{val}'.",
        "next_command": "python main.py market-context-report",
    }


def build_market_context_panel(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Single source for dashboard + market-summary fallback."""
    from src.utils.market_session import get_market_session

    session = get_market_session()
    cache_exists = raw is not None
    raw = raw or {}
    spy = _normalize_trend(raw.get("spy_trend"), field="SPY", cache_exists=cache_exists)
    qqq = _normalize_trend(raw.get("qqq_trend"), field="QQQ", cache_exists=cache_exists)
    vix_regime = str(raw.get("vix_regime") or "missing")
    if vix_regime == "unknown" and raw.get("vix_level") is None:
        vix_explanation = "^VIX close missing — run refresh-market-context."
        vix_next = "python main.py refresh-market-context --safe"
    else:
        vix_explanation = f"VIX level {raw.get('vix_level', '—')} → regime {vix_regime}."
        vix_next = None

    smh = _normalize_trend(
        raw.get("semiconductor_etf_trend"), field="SMH", cache_exists=cache_exists
    )
    overall = "ok"
    if spy["status"] != "ok" or qqq["status"] != "ok":
        overall = "warning" if cache_exists else "missing"

    return {
        "spy_trend": spy["label"],
        "qqq_trend": qqq["label"],
        "vix_regime": vix_regime if vix_regime != "unknown" else "missing",
        "vix_level": raw.get("vix_level"),
        "semiconductor_etf_trend": smh["label"],
        "risk_on_off_label": raw.get("risk_on_off_label") or "—",
        "generated_at": raw.get("generated_at"),
        "source": raw.get("cache_path") or ("data/cache/market_context/market_context_latest.json" if cache_exists else None),
        "freshness_note": raw.get("freshness_note"),
        "market_session_phase": session.phase.value,
        "market_session_label": session.label,
        "news_fetch_ok": session.news_fetch_ok,
        "overall_status": overall,
        "spy_detail": spy,
        "qqq_detail": qqq,
        "smh_detail": smh,
        "vix_detail": {
            "label": vix_regime,
            "explanation": vix_explanation,
            "next_command": vix_next,
        },
        "next_command": "python main.py refresh-market-context --safe"
        if overall != "ok"
        else None,
    }
