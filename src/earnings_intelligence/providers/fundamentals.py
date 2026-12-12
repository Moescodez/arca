"""Provider — fundamentals / Alpha Vantage growth context."""

from __future__ import annotations

from typing import Any, Dict, Optional


def fetch_fundamentals_context(ticker: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    rec = record or {}
    snap = rec.get("fundamentals_snapshot") or {}
    try:
        from src.data.datafill.enrichment_bridge import _load_fundamentals_cache

        cached = _load_fundamentals_cache(ticker.upper()) or {}
        norm = cached.get("normalized") or {}
    except Exception:
        norm = {}

    def _pick(key: str):
        if snap.get(key) is not None:
            return snap.get(key)
        if norm.get(key) is not None:
            return norm.get(key)
        return rec.get(key)

    rev = _pick("revenue_growth")
    earn = _pick("earnings_growth")
    op_margin = _pick("operating_margin") or _pick("profit_margin")
    gross = _pick("gross_margin")
    forward_eps = _pick("forward_eps_estimate") or _pick("forward_eps")
    rating = _pick("analyst_rating_consensus") or _pick("recommendation_key")

    available = any(v is not None for v in (rev, earn, op_margin, gross, forward_eps, rating))
    return {
        "available": available,
        "source": "alpha_vantage",
        "revenue_growth": _safe_float(rev),
        "earnings_growth": _safe_float(earn),
        "operating_margin": _safe_float(op_margin),
        "gross_margin": _safe_float(gross),
        "forward_eps_estimate": forward_eps,
        "analyst_rating_consensus": rating,
    }


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        val = float(value)
        return val if val == val else None
    except (TypeError, ValueError):
        return None
