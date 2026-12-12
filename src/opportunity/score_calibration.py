"""
Phase C — Score calibration, tier refinement, and blocked-reason clarity.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.settings import MIN_RR

TIER_TRADE_READY = "Trade-Ready Opportunities"
TIER_WATCHLIST = "Watchlist Candidates"
TIER_BLOCKED = "Blocked But Interesting"
TIER_OPTIONS = "Options Ideas To Monitor"
TIER_AVOID = "Avoid / Weak Setups"

GRADE_SCORE_FLOORS = {"A": 35.0, "B": 28.0, "C": 18.0, "No Trade": 8.0}

_OUTDATED_FUNDAMENTALS_NOTE = "Fundamentals and earnings not integrated"
_PARTIAL_INTEGRATION_NOTE = "Company/catalyst data partial — verify manually"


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


def should_override_backtest_avoid(record: Dict[str, Any]) -> bool:
    """Allow stronger live setup evidence to override backtest AVOID tiering."""
    if not is_backtest_avoid(record):
        return False
    if record.get("setup_label") == "A" and record.get("data_status") == "OK":
        win = record.get("historical_win_rate")
        if win is not None and float(win) >= 55.0:
            return True
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label == "DEPENDABLE":
        return True
    if record.get("setup_label") in ("A", "B") and record.get("trade_allowed"):
        return True
    return False


def is_risk_fixable(record: Dict[str, Any]) -> bool:
    """BAD_RISK but directionally interesting — belongs on watchlist, not avoid."""
    if record.get("risk_status") != "BAD_RISK":
        return False
    rr = _rr_value(record)
    if rr is not None and rr < MIN_RR:
        return False
    if record.get("data_status") == "BAD_DATA":
        return False
    if is_backtest_avoid(record) and not should_override_backtest_avoid(record):
        return False
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label == "WEAK" and not should_override_backtest_avoid(record):
        return False
    if record.get("setup_label") in ("A", "B", "C") and record.get("trade_bias") in ("long", "short"):
        return True
    return False


def is_historically_terrible(record: Dict[str, Any]) -> bool:
    if is_backtest_avoid(record) and not should_override_backtest_avoid(record):
        return True
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label in ("AVOID", "WEAK") and not should_override_backtest_avoid(record):
        return True
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 60:
        return True
    rr = record.get("historical_avg_realized_rr")
    if rr is not None and float(rr) < 0:
        return True
    return False


def is_options_idea(record: Dict[str, Any]) -> bool:
    """High-volatility / options-worthy names needing chain check."""
    if is_historically_terrible(record):
        return False
    if record.get("data_status") == "BAD_DATA":
        return False
    opts = float(record.get("options_opportunity_score") or 0)
    if opts < 55:
        return False
    label = record.get("options_label")
    if label in ("Avoid Options", "Too Risky", "Stock/ETF Better"):
        return False
    if label in ("Options Suitable", "Needs Chain Check"):
        return True
    tf = record.get("technical_features") or {}
    atr = tf.get("atr")
    price = record.get("current_price") or record.get("latest_close")
    if atr and price:
        try:
            if float(atr) / float(price) * 100 >= 2.5:
                return True
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    meta = record.get("rules_metadata") or {}
    if meta.get("reversal_setup") and opts >= 50:
        return True
    return False


def apply_score_floor(
    record: Dict[str, Any],
    score: float,
    *,
    score_key: Optional[str] = None,
) -> float:
    """Prevent useful setups from showing 0.0 unless truly unusable."""
    if score_key == "trade_ready_score":
        if record.get("risk_status") == "BAD_RISK" or not record.get("trade_allowed"):
            return 0.0
    if record.get("opportunity_tier") == TIER_AVOID and score_key in (
        "watchlist_score",
        "opportunity_score",
    ):
        return round(max(0.0, min(score, 100.0)), 2)
    if record.get("data_status") == "BAD_DATA" and record.get("setup_label") == "No Trade":
        return round(max(0.0, min(score, 100.0)), 2)
    floor = GRADE_SCORE_FLOORS.get(str(record.get("setup_label")), 5.0)
    if record.get("data_status") == "OK":
        floor += 5.0
    elif record.get("data_status") == "WARNING":
        floor += 2.0
    if record.get("trade_bias") in ("long", "short"):
        floor += 3.0
    return round(max(floor, min(score, 100.0)), 2)


def build_blocked_reason_summary(record: Dict[str, Any]) -> str:
    """Plain-language explanation of why a setup is not trade-ready."""
    from src.opportunity.tiers import is_invalidation_too_far, is_trade_ready

    if is_trade_ready(record):
        return "Trade-ready — all gates passed"

    parts: List[str] = []
    data = record.get("data_status")
    if data and data != "OK":
        parts.append(f"Data {data}")

    risk = record.get("risk_status")
    if risk == "BAD_RISK":
        parts.append("Risk gate failed — tighten invalidation or improve R/R")
    elif risk == "WARNING":
        parts.append("Risk warning — review stop/target quality")

    if not record.get("trade_allowed"):
        parts.append("Trade not allowed")

    grade = record.get("setup_label")
    if grade not in ("A", "B"):
        parts.append(f"Rules grade {grade} — needs A/B for trade-ready")

    if is_backtest_avoid(record) and not should_override_backtest_avoid(record):
        parts.append("Backtest AVOID — weak historical edge")

    rr = _rr_value(record)
    if rr is not None and rr < MIN_RR:
        parts.append(f"R/R {rr:.2f} below minimum {MIN_RR}")

    if is_invalidation_too_far(record):
        parts.append("Invalidation too far from price")

    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 45:
        parts.append(f"High false breakout rate ({fb}%)")

    for reason in record.get("block_reasons") or []:
        text = str(reason).strip()
        if text and text not in parts:
            parts.append(text)

    if is_risk_fixable(record):
        parts.append("Fixable risk issue — watch for better entry/confirmation")

    if not parts:
        return "Needs confirmation before trade-ready"
    return "; ".join(dict.fromkeys(parts))


def build_watchlist_note(record: Dict[str, Any]) -> str:
    if is_risk_fixable(record):
        return "Interesting setup — fix risk/entry before sizing"
    if record.get("setup_label") == "C":
        return "Developing setup — wait for grade improvement or confirmation"
    if record.get("opportunity_tier") == TIER_BLOCKED:
        return "Strong rules grade — resolve blockers above"
    return "Monitor for confirmation"


def primary_display_score(record: Dict[str, Any]) -> float:
    tier = record.get("opportunity_tier")
    if tier == TIER_TRADE_READY:
        return float(record.get("trade_ready_score") or 0)
    if tier in (TIER_WATCHLIST, TIER_BLOCKED):
        return float(record.get("watchlist_score") or 0)
    if tier == TIER_OPTIONS:
        return float(record.get("options_opportunity_score") or 0)
    return max(0.0, 100.0 - float(record.get("avoid_score") or 0))


def _has_strategy_integration(record: Dict[str, Any]) -> bool:
    company = record.get("company_evaluation_label")
    if company and company not in ("Missing Data", "ETF / Foundation N/A"):
        return True
    if record.get("quartr_summary_available"):
        return True
    catalyst = record.get("catalyst_type")
    if catalyst and catalyst != "unknown":
        return True
    integrations = record.get("data_integrations") or {}
    if integrations.get("fundamentals") not in (None, "", "missing"):
        return True
    if integrations.get("earnings") not in (None, "", "missing", "etf_not_applicable"):
        return True
    return False


def refresh_outdated_warnings(record: Dict[str, Any]) -> Dict[str, Any]:
    """Replace legacy fundamentals note when strategy layers are present."""
    if not _has_strategy_integration(record):
        return {}
    replacements = {}
    risk_warning = record.get("risk_warning") or ""
    if _OUTDATED_FUNDAMENTALS_NOTE.lower() in risk_warning.lower():
        replacements["risk_warning"] = risk_warning.replace(
            "Fundamentals and earnings not integrated — research only",
            _PARTIAL_INTEGRATION_NOTE,
        ).replace(
            _OUTDATED_FUNDAMENTALS_NOTE,
            _PARTIAL_INTEGRATION_NOTE,
        )
    data_warnings = list(record.get("data_warnings") or [])
    new_warnings = []
    changed = False
    for w in data_warnings:
        if _OUTDATED_FUNDAMENTALS_NOTE.lower() in str(w).lower():
            new_warnings.append(_PARTIAL_INTEGRATION_NOTE)
            changed = True
        else:
            new_warnings.append(w)
    if changed:
        replacements["data_warnings"] = new_warnings
    return replacements


def enrich_score_calibration(record: Dict[str, Any]) -> Dict[str, Any]:
    """Apply Phase C floors, summaries, and tier-aware display score."""
    updates: Dict[str, Any] = {
        "blocked_reason_summary": build_blocked_reason_summary(record),
        "watchlist_note": build_watchlist_note(record),
        "backtest_avoid_overridden": should_override_backtest_avoid(record),
        "risk_fixable": is_risk_fixable(record),
    }
    updates.update(refresh_outdated_warnings(record))

    for key in ("trade_ready_score", "watchlist_score", "options_opportunity_score"):
        if key in record and record[key] is not None:
            updates[key] = apply_score_floor(record, float(record[key]), score_key=key)

    if record.get("risk_status") == "BAD_RISK" or not record.get("trade_allowed"):
        updates["trade_ready_score"] = 0.0

    if "avoid_score" in record and record["avoid_score"] is not None:
        updates["avoid_score"] = round(max(0.0, min(float(record["avoid_score"]), 100.0)), 2)

    record_with_updates = {**record, **updates}
    display = primary_display_score(record_with_updates)
    tier = record_with_updates.get("opportunity_tier")
    if tier == TIER_AVOID:
        display = max(0.0, 100.0 - float(record_with_updates.get("avoid_score") or 0))
        display = min(display, 55.0)
    updates["opportunity_score"] = apply_score_floor(
        record_with_updates, display, score_key="opportunity_score"
    )
    return updates
