"""Phase 10 — multi-timeframe technical indicator refresh."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.research.chart_cache import (
    load_technicals_by_timeframe,
    save_technicals_by_timeframe,
    technicals_by_timeframe_path,
)
from src.research.chart_indicators import compute_chart_indicators
from src.research.chart_timeframe_loader import load_chart_timeframe
from src.research.timeframes import DEFAULT_SCAN_TIMEFRAMES, SUPPORTED_TIMEFRAMES, normalize_timeframe


def _structure_label(trend: str) -> str:
    t = (trend or "").lower()
    if "bull" in t:
        return "bullish structure"
    if "bear" in t:
        return "bearish structure"
    if "neutral" in t or "mixed" in t:
        return "neutral structure"
    if "insufficient" in t:
        return "insufficient data"
    return "manual review required"


def refresh_technicals_for_timeframe(
    ticker: str,
    timeframe: str,
    *,
    safe: bool = True,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    tf = normalize_timeframe(timeframe)
    df, meta = load_chart_timeframe(sym, tf, safe=safe, persist=True)
    ind = compute_chart_indicators(df, sym, tf, fetch_meta=meta)
    trend_raw = ind.get("trend") or {}
    label = trend_raw.get("label") if isinstance(trend_raw, dict) else str(trend_raw or "")
    ind["structure_label"] = _structure_label(label)
    ind["chart_status"] = meta.get("status")
    ind["bars"] = meta.get("bars")
    return ind


def refresh_technicals(
    ticker: str,
    *,
    timeframe: Optional[str] = None,
    all_timeframes: bool = False,
    safe: bool = True,
    persist: bool = True,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    tfs = list(SUPPORTED_TIMEFRAMES) if all_timeframes else ([timeframe] if timeframe else list(DEFAULT_SCAN_TIMEFRAMES))
    by_tf: Dict[str, Any] = {}
    strongest_tf = None
    strongest_score = -1.0

    for tf in tfs:
        ntf = normalize_timeframe(tf)
        ind = refresh_technicals_for_timeframe(sym, ntf, safe=safe)
        by_tf[ntf] = ind
        if ind.get("status") == "ok":
            trend = ind.get("trend") or {}
            score = float(trend.get("score") or 0) if isinstance(trend, dict) else 0.0
            if abs(score) > strongest_score:
                strongest_score = abs(score)
                strongest_tf = ntf

    payload = {
        "ticker": sym,
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "timeframes": by_tf,
        "strongest_timeframe": strongest_tf,
        "artifact_path": str(technicals_by_timeframe_path(sym)),
        "research_only": True,
    }
    if persist:
        save_technicals_by_timeframe(sym, payload)
    return payload


def technicals_status(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    data = load_technicals_by_timeframe(sym)
    if not data:
        return {
            "ticker": sym,
            "status": "missing",
            "timeframes_loaded": 0,
            "artifact_path": str(technicals_by_timeframe_path(sym)),
            "load_command": f"python main.py technicals-refresh --ticker {sym} --all-timeframes",
        }
    tfs = data.get("timeframes") or {}
    return {
        "ticker": sym,
        "status": "loaded",
        "timeframes_loaded": len(tfs),
        "strongest_timeframe": data.get("strongest_timeframe"),
        "timeframes": {
            tf: {
                "structure_label": block.get("structure_label"),
                "chart_status": block.get("chart_status"),
                "bars": block.get("bars"),
            }
            for tf, block in tfs.items()
        },
        "artifact_path": str(technicals_by_timeframe_path(sym)),
        "updated_at": data.get("updated_at"),
        "research_only": True,
    }
