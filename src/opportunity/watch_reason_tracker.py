"""
Phase E — Watchlist reason tracker: why on board, what improves/worsens interest.
Research-only; does not change scoring weights.
"""

from __future__ import annotations

from typing import Any, Dict, List

from src.opportunity.score_calibration import (
    build_blocked_reason_summary,
    build_watchlist_note,
    is_backtest_avoid,
    is_risk_fixable,
)


def _manual_checks(record: Dict[str, Any]) -> List[str]:
    checks: List[str] = []
    if not record.get("quartr_summary_available"):
        checks.append("Import Quartr notes for catalyst context")
    integrations = record.get("data_integrations") or {}
    if integrations.get("sentiment") in ("missing", "skipped"):
        checks.append("Optional news/sentiment review if catalyst matters")
    if record.get("options_label") in ("Needs Chain Check", "Options Suitable"):
        checks.append("Manual options chain review")
    if record.get("backtest_context_stale"):
        checks.append("Refresh pattern-accuracy backtest context")
    if record.get("risk_status") == "BAD_RISK":
        checks.append("Review risk plan — invalidation and R/R")
    if is_backtest_avoid(record):
        checks.append("Review backtest caution before sizing interest")
    return checks


def _what_would_improve(record: Dict[str, Any]) -> str:
    parts: List[str] = []
    if record.get("risk_status") == "BAD_RISK":
        parts.append("tighter invalidation")
        parts.append("better R/R")
    if not record.get("quartr_summary_available"):
        parts.append("Quartr notes")
    if record.get("setup_label") == "C":
        parts.append("grade improvement to B/A")
    vol = record.get("volume_confirmation")
    if vol in (None, "Not confirmed", "Missing"):
        parts.append("stronger volume confirmation")
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 45:
        parts.append("lower false breakout rate in backtest")
    if not parts:
        parts.append("maintain evidence quality and monitor catalysts")
    return "; ".join(dict.fromkeys(parts))


def _what_would_invalidate(record: Dict[str, Any]) -> str:
    parts: List[str] = []
    if record.get("primary_trend") == "bearish" and record.get("trade_bias") == "long":
        parts.append("trend deterioration against bias")
    parts.append("loss of key support")
    parts.append("catalyst deterioration")
    parts.append("fundamentals downgrade")
    if record.get("risk_status") == "BAD_RISK":
        parts.append("risk gate remains failed without improvement")
    return "; ".join(dict.fromkeys(parts))


def _analyst_questions(record: Dict[str, Any]) -> str:
    qs = list(record.get("questions_to_answer_before_deciding") or [])
    board = record.get("research_board_summary") or {}
    extra = board.get("questions_to_answer_before_deciding")
    if extra and extra not in qs:
        qs.append(str(extra))
    if not qs:
        qs.append("Does current evidence support continued manual review?")
    return "; ".join(str(q) for q in qs[:4])


def _manual_review_priority(record: Dict[str, Any]) -> str:
    tier = record.get("opportunity_tier") or ""
    if tier == "Trade-Ready Opportunities":
        return "high"
    if tier in ("Watchlist Candidates", "Blocked But Interesting"):
        return "medium" if is_risk_fixable(record) else "medium-high"
    if tier == "Options Ideas To Monitor":
        return "medium"
    return "low"


def enrich_watch_reason_tracker(record: Dict[str, Any]) -> Dict[str, Any]:
    blocked = build_blocked_reason_summary(record)
    watch_note = build_watchlist_note(record)
    checks = _manual_checks(record)
    watch_reason = blocked if blocked != "Trade-ready — all gates passed" else watch_note
    return {
        "watch_reason": watch_reason,
        "what_would_improve_setup": _what_would_improve(record),
        "what_would_invalidate_interest": _what_would_invalidate(record),
        "next_manual_check": checks[0] if checks else "Monitor for confirmation",
        "analyst_questions": _analyst_questions(record),
        "manual_review_priority": _manual_review_priority(record),
    }
