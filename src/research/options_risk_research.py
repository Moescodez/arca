"""TERMINAL-3 — options risk research calculations (no trade advice)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def compute_option_risk_research(
    contract: Dict[str, Any],
    *,
    record: Optional[Dict[str, Any]] = None,
    target: Optional[float] = None,
    invalidation: Optional[float] = None,
) -> Dict[str, Any]:
    """Research-only premium/breakeven/move estimates."""
    rec = record or {}
    rp = rec.get("risk_plan") or {}
    target = target or rp.get("target_price")
    invalidation = invalidation or rp.get("invalidation_price")
    underlying = contract.get("underlying_price") or rec.get("current_price")
    strike = contract.get("strike")
    mid = contract.get("mid")
    opt_type = str(contract.get("option_type") or "call").lower()
    dte = contract.get("days_to_expiration") or 0
    earnings = rec.get("next_earnings_date")

    premium = mid if mid is not None else None
    breakeven = None
    dist_to_be_pct = None
    move_needed_pct = None

    if premium is not None and strike is not None:
        try:
            s, p = float(strike), float(premium)
            if opt_type == "call":
                breakeven = round(s + p, 4)
            else:
                breakeven = round(s - p, 4)
            if underlying and breakeven:
                dist_to_be_pct = round((breakeven - float(underlying)) / float(underlying) * 100, 2)
        except (TypeError, ValueError):
            pass

    if target and breakeven and float(target) != float(breakeven):
        try:
            move_needed_pct = round((float(target) - float(breakeven)) / float(breakeven) * 100, 2)
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    earnings_before_exp = False
    if earnings and contract.get("expiration"):
        try:
            from datetime import datetime

            ed = datetime.fromisoformat(str(earnings)[:10])
            ex = datetime.fromisoformat(str(contract["expiration"])[:10])
            earnings_before_exp = ed <= ex
        except Exception:
            pass

    theta_note = None
    theta = contract.get("theta")
    if theta not in (None, "missing") and isinstance(theta, (int, float)):
        theta_note = f"Theta {theta:.4f} — time decay research note only; not a trade instruction."

    iv_risk = "unknown"
    iv = contract.get("implied_volatility")
    if iv is None or iv == "missing":
        iv_risk = "missing_iv"
    elif isinstance(iv, (int, float)) and iv > 0.8:
        iv_risk = "elevated_iv"

    return {
        "contract_symbol": contract.get("contract_symbol"),
        "premium_at_risk_estimate": premium,
        "max_premium_at_risk": premium,
        "breakeven_estimate": breakeven,
        "distance_to_breakeven_pct": dist_to_be_pct,
        "target_to_breakeven_relationship": _target_rel(target, breakeven, opt_type),
        "invalidation_to_premium_relationship": _invalidation_rel(invalidation, underlying, premium),
        "required_underlying_move_pct": move_needed_pct,
        "expiration_runway_days": dte,
        "earnings_before_expiration": earnings_before_exp,
        "liquidity_risk": contract.get("liquidity_label"),
        "iv_risk": iv_risk,
        "theta_time_decay_note": theta_note,
        "manual_review_notes": _manual_notes(contract, earnings_before_exp, iv_risk),
        "research_only": True,
    }


def enrich_contracts_with_risk(
    contracts: List[Dict[str, Any]],
    *,
    record: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    out = []
    for c in contracts:
        risk = compute_option_risk_research(c, record=record)
        out.append({**c, "risk_research": risk})
    return out


def _target_rel(target, breakeven, opt_type: str) -> str:
    if not target or not breakeven:
        return "insufficient data — manual review required"
    try:
        if opt_type == "call" and float(target) > float(breakeven):
            return "target above breakeven — structure alignment possible"
        if opt_type == "put" and float(target) < float(breakeven):
            return "target below breakeven — structure alignment possible"
        return "target/breakeven relationship unclear — manual review required"
    except (TypeError, ValueError):
        return "insufficient data"


def _invalidation_rel(invalidation, underlying, premium) -> str:
    if not invalidation or not underlying:
        return "invalidation level unavailable"
    return f"Structural invalidation at {invalidation} — premium at risk estimate {premium}"


def _manual_notes(contract: Dict[str, Any], earnings_risk: bool, iv_risk: str) -> List[str]:
    notes = []
    if earnings_risk:
        notes.append("Earnings occurs before expiration — earnings risk flagged")
    if iv_risk == "missing_iv":
        notes.append("IV unavailable — missing_iv")
    if contract.get("liquidity_label") in ("THIN_LIQUIDITY", "AVOID_RESEARCH"):
        notes.append("Liquidity screen — manual review required")
    return notes or ["Standard options research review required"]
