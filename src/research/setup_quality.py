"""TERMINAL-4 — setup quality diagnosis layer."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

SetupLabel = str  # A_PLUS_RESEARCH_SETUP | A_RESEARCH_SETUP | B_WATCHLIST_SETUP | C_WEAK_SETUP | BLOCKED_SETUP | INSUFFICIENT_DATA


def evaluate_setup_quality(
    confluence: Dict[str, Any],
    record: Optional[Dict[str, Any]] = None,
    *,
    earnings_conf: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Final setup-quality diagnosis from confluence and record context."""
    rec = record or {}
    score = float(confluence.get("confluence_score") or 0)
    label = confluence.get("confluence_label") or "INSUFFICIENT_DATA"
    blockers = list(confluence.get("blockers") or [])
    conflicts = list(confluence.get("primary_conflicts") or [])
    missing = list(confluence.get("missing_data") or [])

    setup_label = _map_setup_label(score, label, blockers, missing)
    setup_type = _infer_setup_type(rec, confluence, earnings_conf)
    timeframe = _infer_timeframe(rec, confluence)

    why = _why_it_matters(confluence, setup_label)
    confirms = _what_confirms(rec, confluence)
    invalidates = _what_invalidates(rec, confluence, blockers)
    watch_next = confluence.get("next_research_action") or "Refresh ticker and confluence data."

    payload = {
        "ticker": confluence.get("ticker"),
        "setup_quality_label": setup_label,
        "setup_type": setup_type,
        "setup_timeframe": timeframe,
        "confluence_score": score,
        "confluence_label": label,
        "why_it_matters": why,
        "what_confirms_it": confirms,
        "what_invalidates_it": invalidates,
        "what_to_watch_next": watch_next,
        "blocking_reasons": blockers,
        "primary_conflicts": conflicts,
        "manual_review_required": confluence.get("manual_review_required", True),
        "research_only": True,
    }
    return payload


def _map_setup_label(score: float, conf_label: str, blockers: List[str], missing: List[str]) -> SetupLabel:
    if "evidence_gate_block" in blockers or conf_label == "BLOCKED_CONFLUENCE":
        return "BLOCKED_SETUP"
    if conf_label == "INSUFFICIENT_DATA" or len(missing) >= 4:
        return "INSUFFICIENT_DATA"
    if score >= 85 and conf_label == "HIGH_CONFLUENCE_RESEARCH":
        return "A_PLUS_RESEARCH_SETUP"
    if score >= 75:
        return "A_RESEARCH_SETUP"
    if score >= 55:
        return "B_WATCHLIST_SETUP"
    if score >= 35:
        return "C_WEAK_SETUP"
    return "BLOCKED_SETUP"


def _infer_setup_type(rec: Dict[str, Any], confluence: Dict[str, Any], earnings_conf: Optional[Dict[str, Any]]) -> str:
    ec = earnings_conf or {}
    status = ec.get("earnings_options_status") or ""
    if status == "POST_EARNINGS_WINDOW":
        return "post_earnings_followthrough"
    if status in ("EARNINGS_TOO_CLOSE", "EARNINGS_BEFORE_EXPIRATION"):
        return "earnings_runup"
    trend = str(rec.get("trend") or "").lower()
    patterns = confluence.get("pattern_summary") or {}
    if patterns.get("has_breakout"):
        return "breakout_retest"
    if "bear" in trend and "bull" in str(confluence.get("primary_conflicts") or ""):
        return "reversal_candidate"
    if "bull" in trend:
        return "trend_continuation"
    if rec.get("near_support") or rec.get("near_resistance"):
        return "consolidation_watch"
    return "no_clear_setup"


def _infer_timeframe(rec: Dict[str, Any], confluence: Dict[str, Any]) -> str:
    bt = (rec.get("analyst_reports") or {}).get("backtest") or {}
    sample = int(bt.get("sample_size") or rec.get("historical_sample_size") or 0)
    dte = (confluence.get("earnings_options") or {}).get("contract_dte")
    if dte and dte >= 120:
        return "multi-month"
    if sample >= 30:
        return "multi-week"
    atr_pct = rec.get("atr_pct") or 0
    try:
        if float(atr_pct) >= 5:
            return "intraday"
    except (TypeError, ValueError):
        pass
    return "swing"


def _why_it_matters(confluence: Dict[str, Any], setup_label: str) -> str:
    strengths = confluence.get("primary_strengths") or []
    if setup_label in ("A_PLUS_RESEARCH_SETUP", "A_RESEARCH_SETUP"):
        return f"Multiple research layers align: {', '.join(strengths[:3]) or 'structure and strategy context'}. Manual review still required."
    if setup_label == "B_WATCHLIST_SETUP":
        return "Partial alignment — suitable for watchlist research, not promotion without confirmation."
    if setup_label == "BLOCKED_SETUP":
        return "Evidence gates or structural blockers prevent confluence upgrade."
    return "Insufficient verified data for setup-quality diagnosis."


def _what_confirms(rec: Dict[str, Any], confluence: Dict[str, Any]) -> List[str]:
    out = []
    if confluence.get("score_breakdown", {}).get("risk_plan_quality", 0) >= 70:
        out.append("Structural risk plan with target and invalidation")
    if confluence.get("score_breakdown", {}).get("strategy_match", 0) >= 60:
        out.append("Strategy match supports thesis")
    if (confluence.get("earnings_options") or {}).get("earnings_options_status") == "CLEAN_RUNWAY":
        out.append("Clean earnings/catalyst runway for selected DTE window")
    if not out:
        out.append("Run ticker-refresh and confluence-report for confirmation checklist")
    return out


def _what_invalidates(rec: Dict[str, Any], confluence: Dict[str, Any], blockers: List[str]) -> List[str]:
    out = []
    rp = rec.get("risk_plan") or {}
    inv = rp.get("invalidation_price")
    if inv:
        out.append(f"Structural invalidation below {inv}")
    for b in blockers[:4]:
        out.append(b.replace("_", " "))
    conflicts = confluence.get("primary_conflicts") or []
    out.extend(conflicts[:3])
    return out or ["No explicit invalidation mapped — manual review required"]
