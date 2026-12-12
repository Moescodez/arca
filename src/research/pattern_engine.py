"""Phase 10 — pattern scan orchestrator."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pandas as pd

from src.research.chart_cache import load_patterns_by_timeframe, patterns_by_timeframe_path, save_patterns_by_timeframe
from src.research.chart_timeframe_loader import load_chart_timeframe
from src.research.pattern_detection_rules import run_all_pattern_rules
from src.research.pattern_outcomes import attach_outcome_hints
from src.research.pattern_quality import dedupe_patterns, rank_patterns
from src.research.timeframes import DEFAULT_SCAN_TIMEFRAMES, SUPPORTED_TIMEFRAMES, normalize_timeframe


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def scan_patterns_for_timeframe(
    ticker: str,
    timeframe: str,
    *,
    safe: bool = True,
    df: Optional[pd.DataFrame] = None,
    fetch_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    tf = normalize_timeframe(timeframe)
    if df is None:
        df, fetch_meta = load_chart_timeframe(sym, tf, safe=safe, persist=True)

    meta = dict(fetch_meta or {})
    raw = run_all_pattern_rules(df, sym, tf)
    patterns = attach_outcome_hints(rank_patterns(dedupe_patterns(raw)))

    return {
        "ticker": sym,
        "timeframe": tf,
        "generated_at": _now(),
        "chart_status": meta.get("status"),
        "bars_scanned": meta.get("bars", len(df)),
        "patterns": patterns,
        "pattern_count": len([p for p in patterns if p.get("status") != "insufficient_data"]),
        "scan_reason": "No patterns detected" if not patterns else f"{len(patterns)} pattern candidate(s)",
        "research_only": True,
    }


def scan_patterns(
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
    all_patterns: List[Dict[str, Any]] = []

    for tf in tfs:
        ntf = normalize_timeframe(tf)
        result = scan_patterns_for_timeframe(sym, ntf, safe=safe)
        by_tf[ntf] = result
        all_patterns.extend(result.get("patterns") or [])

    payload = {
        "ticker": sym,
        "updated_at": _now(),
        "timeframes": by_tf,
        "patterns": rank_patterns(dedupe_patterns(all_patterns)),
        "pattern_count": len(all_patterns),
        "artifact_path": str(patterns_by_timeframe_path(sym)),
        "research_only": True,
    }
    if persist:
        save_patterns_by_timeframe(sym, payload)
    return payload


def pattern_status(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    data = load_patterns_by_timeframe(sym)
    if not data:
        return {
            "ticker": sym,
            "status": "missing",
            "timeframes_scanned": 0,
            "pattern_count": 0,
            "artifact_path": str(patterns_by_timeframe_path(sym)),
            "load_command": f"python main.py pattern-scan --ticker {sym} --all-timeframes",
        }
    return {
        "ticker": sym,
        "status": "loaded",
        "timeframes_scanned": len(data.get("timeframes") or {}),
        "pattern_count": data.get("pattern_count", 0),
        "artifact_path": str(patterns_by_timeframe_path(sym)),
        "updated_at": data.get("updated_at"),
        "research_only": True,
    }
