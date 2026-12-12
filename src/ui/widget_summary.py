"""Widget summary API — fast cache-only payload for home-screen widgets."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from configs.settings import SCHEDULER_TICKERS
from src.ui.ticker_manifest_page import load_ticker_artifacts

WIDGET_MIN_TICKERS = ("QQQ", "SPY", "NVDA")


def _widget_ticker_list() -> List[str]:
    seen: set[str] = set()
    ordered: List[str] = []
    for sym in list(WIDGET_MIN_TICKERS) + list(SCHEDULER_TICKERS):
        s = str(sym).strip().upper()
        if s and s not in seen:
            seen.add(s)
            ordered.append(s)
    return ordered


def _ticker_summary(sym: str, unified: Dict[str, Any], evaluations: Dict[str, Any]) -> Dict[str, Any]:
    market = unified.get("market_data") or {}
    technical = evaluations.get("technical") or {}
    macro_eval = evaluations.get("macro") or {}
    thesis = evaluations.get("final_thesis") or {}
    vol_conf = (technical.get("volume_confirmation") or {}).get("status") or "—"

    trend = (unified.get("trend") or {}).get("classification") or technical.get("trend_signal") or "—"

    return {
        "close": market.get("last_close"),
        "trend": trend,
        "rsi_status": technical.get("rsi_status") or "—",
        "rsi_14": market.get("rsi_14"),
        "volume_confirmation": vol_conf,
        "tracking_score": thesis.get("tracking_score"),
        "overall_bias": thesis.get("overall_bias") or "—",
        "volatility_regime": macro_eval.get("volatility_regime") or "—",
        "generated_at": evaluations.get("generated_at") or unified.get("generated_at"),
    }


def _pick_vix_regime(tickers: Dict[str, Dict[str, Any]]) -> str:
    for sym in ("QQQ", "SPY"):
        block = tickers.get(sym) or {}
        regime = block.get("volatility_regime")
        if regime and regime != "—":
            return str(regime)
    for block in tickers.values():
        regime = block.get("volatility_regime")
        if regime and regime != "—":
            return str(regime)
    return "unknown"


def _pick_top_setup(tickers: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    best: Optional[Tuple[str, float, str]] = None
    for sym, block in tickers.items():
        raw = block.get("tracking_score")
        try:
            score = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            score = None
        if score is None:
            continue
        bias = str(block.get("overall_bias") or "—")
        if best is None or score > best[1]:
            best = (sym, score, bias)
    if best is None:
        return None
    return {"ticker": best[0], "score": best[1], "bias": best[2]}


def build_widget_summary_payload() -> Dict[str, Any]:
    """Read unified_state + analyst_evaluations from disk only — no live fetch."""
    tickers_out: Dict[str, Dict[str, Any]] = {}

    for sym in _widget_ticker_list():
        unified, evaluations = load_ticker_artifacts(sym)
        if not unified and not evaluations:
            continue
        tickers_out[sym] = _ticker_summary(sym, unified or {}, evaluations or {})

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": tickers_out,
        "vix_regime": _pick_vix_regime(tickers_out),
        "top_setup": _pick_top_setup(tickers_out),
        "research_only": True,
    }
