"""FULL TERMINAL — manual pattern annotations (user-drawn / imported)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.research.ticker_data import load_artifact, save_artifact

MANUAL_LABEL = "Manual Annotation — requires review"


def list_manual_patterns(ticker: str) -> Dict[str, Any]:
    data = load_artifact(ticker, "manual_patterns.json") or {"patterns": []}
    return {"ticker": ticker.upper(), "patterns": data.get("patterns") or [], "research_only": True}


def add_manual_pattern_from_args(
    ticker: str,
    *,
    pattern_type: str,
    timeframe: str = "1D",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    confirmation: Optional[float] = None,
    invalidation: Optional[float] = None,
    target: Optional[float] = None,
    notes: str = "",
    support_points: Optional[List[float]] = None,
    resistance_points: Optional[List[float]] = None,
) -> Dict[str, Any]:
    entry = {
        "id": f"mp_{ticker.upper()}_{uuid.uuid4().hex[:10]}",
        "ticker": ticker.upper(),
        "pattern_type": pattern_type,
        "pattern_name": pattern_type,
        "timeframe": timeframe,
        "start_date": start_date,
        "end_date": end_date,
        "confirmation_level": confirmation,
        "invalidation_level": invalidation,
        "target_level": target,
        "invalidation_candidate": invalidation,
        "target_candidate": target,
        "support_points": support_points or [],
        "resistance_points": resistance_points or [],
        "notes": notes,
        "source": "manual",
        "status": "active",
        "manual_review_required": True,
        "label": MANUAL_LABEL,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    return add_manual_pattern(ticker, entry)


def add_manual_pattern(ticker: str, pattern: Dict[str, Any]) -> Dict[str, Any]:
    sym = ticker.upper()
    data = load_artifact(sym, "manual_patterns.json") or {"patterns": []}
    patterns: List[Dict[str, Any]] = list(data.get("patterns") or [])
    entry = {
        **pattern,
        "id": pattern.get("id") or f"mp_{sym}_{uuid.uuid4().hex[:10]}",
        "ticker": sym,
        "pattern_name": pattern.get("pattern_name") or pattern.get("pattern_type") or "manual",
        "source": "manual",
        "label": pattern.get("label") or MANUAL_LABEL,
        "manual_review_required": True,
        "created_at": pattern.get("created_at")
        or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }
    if not entry.get("status"):
        entry["status"] = "active"
    patterns.append(entry)
    save_artifact(sym, "manual_patterns.json", {"patterns": patterns, "source_status": "manual"})
    return entry


def validate_manual_patterns(ticker: str) -> Dict[str, Any]:
    from src.research.pattern_validity import assess_pattern_validity
    from src.app.ticker_terminal import load_ticker_record

    sym = ticker.upper()
    data = load_artifact(sym, "manual_patterns.json") or {"patterns": []}
    rec = load_ticker_record(sym) or {}
    price = rec.get("current_price")
    validated = []
    for p in data.get("patterns") or []:
        enriched = assess_pattern_validity(
            {
                **p,
                "direction": p.get("direction") or "bullish",
                "detected_at": p.get("created_at") or p.get("start_date"),
            },
            current_price=price,
        )
        enriched["label"] = MANUAL_LABEL
        enriched["manual_review_required"] = True
        validated.append(enriched)
    save_artifact(sym, "manual_patterns.json", {"patterns": validated, "source_status": "manual"})
    return {"ticker": sym, "validated_count": len(validated), "patterns": validated}
