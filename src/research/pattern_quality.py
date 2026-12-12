"""Phase 10 — pattern quality scoring and deduplication."""

from __future__ import annotations

from typing import Any, Dict, List


def score_pattern_quality(pattern: Dict[str, Any]) -> Dict[str, Any]:
    """Adjust confidence based on evidence strength — never inflate above strictness."""
    p = dict(pattern)
    evidence = p.get("evidence_points") or []
    strictness = float(p.get("strictness_score") or 0.4)
    confidence = float(p.get("confidence") or 0.5)
    bars = int(p.get("bars_used") or 0)

    if not evidence:
        confidence = min(confidence, 0.35)
        p["warnings"] = list(p.get("warnings") or []) + ["Weak evidence points"]
    if bars < 25:
        confidence = min(confidence, 0.45)
    if p.get("confirmation_level") is None or p.get("invalidation_level") is None:
        confidence = min(confidence, 0.4)
        p["status"] = "candidate"
        p["manual_review_required"] = True

    confidence = min(confidence, strictness + 0.15)
    p["confidence"] = round(confidence, 3)
    if confidence < 0.45:
        p["status"] = p.get("status") if p.get("status") != "confirmed" else "candidate"
    return p


def dedupe_patterns(patterns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set = set()
    out: List[Dict[str, Any]] = []
    for p in patterns:
        if p.get("pattern_name") == "none" and p.get("status") == "insufficient_data":
            continue
        key = (p.get("pattern_name"), p.get("timeframe"), p.get("start_index"), p.get("end_index"))
        if key in seen:
            continue
        seen.add(key)
        out.append(score_pattern_quality(p))
    return out


def rank_patterns(patterns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(patterns, key=lambda p: float(p.get("confidence") or 0), reverse=True)
