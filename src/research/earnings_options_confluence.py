"""TERMINAL-4 — earnings + options timing confluence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def evaluate_earnings_options_confluence(
    record: Dict[str, Any],
    *,
    options_match: Optional[Dict[str, Any]] = None,
    options_research: Optional[Dict[str, Any]] = None,
    min_dte: int = 90,
) -> Dict[str, Any]:
    """Research-only earnings/catalyst timing vs options expiration runway."""
    sym = str(record.get("ticker") or "").upper()
    earnings_date = record.get("next_earnings_date")
    options_match = options_match or {}
    options_research = options_research or {}
    best = (options_match.get("best_contracts_by_research_quality") or options_research.get("best_research_contracts") or [])[:1]
    contract = best[0] if best else {}
    expiration = contract.get("expiration")
    dte = contract.get("days_to_expiration")

    if not earnings_date:
        return {
            "ticker": sym,
            "earnings_options_status": "NO_EARNINGS_DATA",
            "earnings_risk_label": "UNKNOWN_EARNINGS_RISK",
            "explanation": "Next earnings date unavailable — earnings/catalyst timing risk unknown. Manual review required.",
            "manual_review_required": True,
            "research_only": True,
        }

    now = datetime.now(timezone.utc)
    try:
        ed = datetime.fromisoformat(str(earnings_date)[:10]).replace(tzinfo=timezone.utc)
        days_to_earnings = (ed - now).days
    except Exception:
        days_to_earnings = None

    earnings_before_exp = False
    if expiration and earnings_date:
        try:
            ex = datetime.fromisoformat(str(expiration)[:10]).replace(tzinfo=timezone.utc)
            earnings_before_exp = ed <= ex
        except Exception:
            pass

    status = "CLEAN_RUNWAY"
    risk = "LOW_EARNINGS_RISK"
    parts: List[str] = []

    if days_to_earnings is not None:
        if days_to_earnings <= 7:
            status = "EARNINGS_TOO_CLOSE"
            risk = "HIGH_EARNINGS_RISK"
            parts.append(f"Earnings in {days_to_earnings} days — earnings/catalyst timing risk elevated.")
        elif days_to_earnings <= 21:
            status = "EARNINGS_TOO_CLOSE"
            risk = "MODERATE_EARNINGS_RISK"
            parts.append(f"Earnings within {days_to_earnings} days — monitor catalyst timing.")
        elif days_to_earnings < 0:
            status = "POST_EARNINGS_WINDOW"
            risk = "MODERATE_EARNINGS_RISK"
            parts.append("Post-earnings window — verify follow-through before confluence upgrade.")
        else:
            parts.append(f"Earnings in {days_to_earnings} days — runway context for research.")

    if earnings_before_exp and dte:
        status = "EARNINGS_BEFORE_EXPIRATION"
        risk = "HIGH_EARNINGS_RISK" if risk != "LOW_EARNINGS_RISK" else "MODERATE_EARNINGS_RISK"
        parts.append("Earnings occurs before selected contract expiration — earnings/catalyst timing risk flagged.")

    if dte and dte >= min_dte and status == "CLEAN_RUNWAY":
        parts.append(f"Contract DTE {dte} provides research runway (preferred {min_dte}+ days).")

    liq = contract.get("liquidity_label")
    if liq in ("AVOID_RESEARCH", "INSUFFICIENT_DATA", "THIN_LIQUIDITY"):
        parts.append("Options liquidity screen — contract may not pass liquidity review.")
        if risk == "LOW_EARNINGS_RISK":
            risk = "MODERATE_EARNINGS_RISK"

    runup = _runup_note(record)
    if runup:
        parts.append(runup)

    return {
        "ticker": sym,
        "earnings_date": earnings_date,
        "days_to_earnings": days_to_earnings,
        "contract_expiration": expiration,
        "contract_dte": dte,
        "earnings_options_status": status,
        "earnings_risk_label": risk,
        "earnings_before_expiration": earnings_before_exp,
        "explanation": " ".join(parts) or "Earnings/options timing context pending manual review.",
        "manual_review_required": risk in ("HIGH_EARNINGS_RISK", "UNKNOWN_EARNINGS_RISK"),
        "research_only": True,
    }


def _runup_note(record: Dict[str, Any]) -> Optional[str]:
    try:
        from src.research.earnings_runup_study import load_latest_earnings_runup_study

        sym = str(record.get("ticker") or "").upper()
        study = load_latest_earnings_runup_study(sym)
        if not study:
            return None
        label = study.get("runup_label") or study.get("summary_label")
        if label:
            return f"Historical pre-earnings behavior: {label} — not a trade signal."
    except Exception:
        pass
    return None
