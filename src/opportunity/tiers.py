"""
Phase 16.1 + C — Opportunity tier classification and trade-ready gates.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.settings import MIN_RR
from src.opportunity.score_calibration import (
    is_historically_terrible,
    is_options_idea,
    is_risk_fixable,
    should_override_backtest_avoid,
)

TIER_TRADE_READY = "Trade-Ready Opportunities"
TIER_WATCHLIST = "Watchlist Candidates"
TIER_BLOCKED = "Blocked But Interesting"
TIER_OPTIONS = "Options Ideas To Monitor"
TIER_AVOID = "Avoid / Weak Setups"


def _rr_value(record: Dict[str, Any]) -> Optional[float]:
    rp = record.get("risk_plan") or {}
    rr = rp.get("risk_reward_ratio")
    if rr is None:
        rr = record.get("risk_reward_ratio")
    if rr is None:
        return None
    try:
        return float(rr)
    except (TypeError, ValueError):
        return None


def is_backtest_avoid(record: Dict[str, Any]) -> bool:
    if record.get("avoid_label") == "AVOID":
        return True
    if record.get("backtest_warning") == "AVOID":
        return True
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    return label == "AVOID"


def is_avoid_weak(record: Dict[str, Any]) -> bool:
    if record.get("data_status") == "BAD_DATA":
        return True
    if record.get("options_label") in ("Too Risky", "Avoid Options"):
        if is_backtest_avoid(record):
            return True
        if record.get("risk_status") == "BAD_RISK":
            rr = _rr_value(record)
            if rr is not None and rr < MIN_RR:
                return True
    rr = _rr_value(record)
    if rr is not None and rr < MIN_RR:
        if record.get("risk_status") == "BAD_RISK" and not is_risk_fixable(record):
            return True
        if record.get("setup_label") == "No Trade":
            return True
    if is_historically_terrible(record):
        return True
    if record.get("setup_label") == "No Trade" and is_backtest_avoid(record):
        return True
    if record.get("setup_label") == "No Trade" and record.get("risk_status") == "BAD_RISK":
        if not is_risk_fixable(record):
            return True
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 65 and record.get("setup_label") == "No Trade":
        return True
    return False


def is_invalidation_too_far(record: Dict[str, Any]) -> bool:
    rp = record.get("risk_plan") or {}
    quality = rp.get("invalidation_quality") or record.get("invalidation_quality")
    if quality in ("WIDE", "BAD"):
        return True
    dist = rp.get("invalidation_distance_pct")
    if dist is None:
        dist = record.get("invalidation_distance_pct")
    if dist is not None and float(dist) > 15.0:
        return True
    block_reasons = record.get("block_reasons") or []
    return any("invalidation distance too far" in str(r).lower() for r in block_reasons)


def is_trade_ready(record: Dict[str, Any]) -> bool:
    if record.get("data_status") != "OK":
        return False
    if record.get("risk_status") not in ("OK", "WARNING"):
        return False
    if not record.get("trade_allowed"):
        return False
    if record.get("setup_label") not in ("A", "B"):
        return False
    if is_backtest_avoid(record) and not should_override_backtest_avoid(record):
        return False
    rr = _rr_value(record)
    if rr is None or rr < MIN_RR:
        return False
    rp = record.get("risk_plan") or {}
    rr_quality = rp.get("rr_quality") or record.get("rr_quality")
    if rr_quality == "BAD":
        return False
    if is_invalidation_too_far(record):
        return False
    return True


def is_blocked_interesting(record: Dict[str, Any]) -> bool:
    if is_avoid_weak(record) or is_trade_ready(record) or is_risk_fixable(record):
        return False
    if record.get("setup_label") not in ("A", "B"):
        return False
    if record.get("data_status") == "BAD_DATA":
        return False
    if record.get("risk_status") == "BAD_RISK":
        return False
    return not record.get("trade_allowed")


def is_watchlist_candidate(record: Dict[str, Any]) -> bool:
    if is_avoid_weak(record) or is_trade_ready(record):
        return False
    if is_risk_fixable(record):
        return True
    if is_blocked_interesting(record):
        return False
    if record.get("data_status") == "BAD_DATA":
        return False
    if record.get("setup_label") in ("A", "B", "C"):
        bias = record.get("trade_bias")
        return bias in ("long", "short") or bias is None
    if record.get("setup_label") == "No Trade" and record.get("data_status") in ("OK", "WARNING"):
        return not is_historically_terrible(record)
    return False


def classify_opportunity_tier(record: Dict[str, Any]) -> str:
    if is_avoid_weak(record):
        return TIER_AVOID
    if is_trade_ready(record):
        return TIER_TRADE_READY
    if is_blocked_interesting(record):
        return TIER_BLOCKED
    if is_options_idea(record):
        return TIER_OPTIONS
    if is_watchlist_candidate(record):
        return TIER_WATCHLIST
    return TIER_AVOID


def _tier_summary_row(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ticker": record.get("ticker"),
        "sector": record.get("sector"),
        "theme": record.get("theme"),
        "category": record.get("category"),
        "universe": record.get("universe"),
        "setup_label": record.get("setup_label"),
        "trade_bias": record.get("trade_bias"),
        "trade_allowed": record.get("trade_allowed", False),
        "data_status": record.get("data_status"),
        "risk_status": record.get("risk_status"),
        "opportunity_score": record.get("opportunity_score"),
        "opportunity_rank": record.get("opportunity_rank"),
        "opportunity_tier": record.get("opportunity_tier"),
        "rr": _rr_value(record),
        "historical_dependability_label": record.get("historical_dependability_label"),
        "backtest_context_note": record.get("backtest_context_note"),
        "block_reasons": record.get("block_reasons") or [],
        "blocked_reason_summary": record.get("blocked_reason_summary"),
        "watchlist_note": record.get("watchlist_note"),
        "trade_ready_score": record.get("trade_ready_score"),
        "watchlist_score": record.get("watchlist_score"),
        "options_opportunity_score": record.get("options_opportunity_score"),
        "avoid_score": record.get("avoid_score"),
        "options_label": record.get("options_label"),
        "likely_option_style": record.get("likely_option_style"),
        "expected_holding_window": record.get("expected_holding_window"),
        "manual_chain_check_required": record.get("manual_chain_check_required"),
        "risk_fixable": record.get("risk_fixable"),
        "setup_style_category": record.get("setup_style_category"),
        "discount_label": record.get("discount_label"),
        "discount_zone_score": record.get("discount_zone_score"),
        "distance_from_20d_low": record.get("distance_from_20d_low"),
        "nearest_support": record.get("nearest_support"),
        "reclaim_signal": record.get("reclaim_signal"),
        "accumulation_watch": record.get("accumulation_watch"),
        "analyst_reports": record.get("analyst_reports"),
        "research_board_summary": record.get("research_board_summary"),
        "research_classification": (record.get("analyst_reports") or {}).get(
            "research_board", {}
        ).get("research_classification"),
    }


def build_opportunity_tiers(records: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Split ranked records into opportunity tiers."""
    trade_ready: List[Dict[str, Any]] = []
    watchlist: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    options_ideas: List[Dict[str, Any]] = []
    avoid: List[Dict[str, Any]] = []

    for record in records:
        rec = dict(record)
        tier = classify_opportunity_tier(rec)
        rec["opportunity_tier"] = tier
        row = _tier_summary_row(rec)

        if tier == TIER_TRADE_READY:
            if rec.get("trade_allowed"):
                trade_ready.append(row)
            else:
                rec["opportunity_tier"] = classify_opportunity_tier(rec)
                row = _tier_summary_row(rec)
                tier = rec["opportunity_tier"]
                if tier == TIER_WATCHLIST:
                    watchlist.append(row)
                elif tier == TIER_BLOCKED:
                    blocked.append(row)
                elif tier == TIER_OPTIONS:
                    options_ideas.append(row)
                else:
                    avoid.append(row)
        elif tier == TIER_WATCHLIST:
            watchlist.append(row)
        elif tier == TIER_BLOCKED:
            blocked.append(row)
        elif tier == TIER_OPTIONS:
            options_ideas.append(row)
        else:
            avoid.append(row)

    sort_key = lambda r: (r.get("opportunity_rank") or 9999)
    for bucket in (trade_ready, watchlist, blocked, options_ideas, avoid):
        bucket.sort(key=sort_key)

    return {
        "trade_ready_opportunities": trade_ready,
        "watchlist_candidates": watchlist,
        "blocked_interesting": blocked,
        "options_ideas_to_monitor": options_ideas,
        "avoid_weak_setups": avoid,
    }
