"""TERMINAL-3 — options contract liquidity scoring."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.data.options_provider import load_options_config

LiquidityLabel = str  # HIGH_LIQUIDITY | ACCEPTABLE_LIQUIDITY | THIN_LIQUIDITY | AVOID_RESEARCH | INSUFFICIENT_DATA


def score_contract_liquidity(contract: Dict[str, Any], *, cfg: Optional[Dict[str, Any]] = None, skip_dte_penalty: bool = False) -> Dict[str, Any]:
    """Score one contract 0–100 with reasons — no fabrication."""
    cfg = cfg or load_options_config()
    dte_cfg = cfg.get("dte") or {}
    spread_cfg = cfg.get("spread") or {}
    oi_cfg = cfg.get("open_interest") or {}
    vol_cfg = cfg.get("volume") or {}

    reasons: List[str] = []
    score = 70.0

    bid = contract.get("bid")
    ask = contract.get("ask")
    mid = contract.get("mid")
    oi = contract.get("open_interest") or 0
    vol = contract.get("volume") or 0
    dte = contract.get("days_to_expiration") or 0
    strike = contract.get("strike")
    underlying = contract.get("underlying_price")

    if bid is None or ask is None or (bid == 0 and ask == 0):
        reasons.append("missing_bid_ask")
        score -= 35
    elif mid and mid > 0:
        spread_pct = ((ask - bid) / mid) * 100 if ask and bid else 100
        contract["spread_pct"] = round(spread_pct, 2)
        if spread_pct > float(spread_cfg.get("weak_pct") or 20):
            reasons.append("spread_too_wide")
            score -= 30
        elif spread_pct > float(spread_cfg.get("acceptable_pct") or 10):
            reasons.append("spread_too_wide")
            score -= 15
        elif spread_pct <= float(spread_cfg.get("excellent_pct") or 5):
            reasons.append("acceptable_liquidity")
            score += 5

    if oi < int(oi_cfg.get("acceptable") or 250):
        reasons.append("low_open_interest")
        score -= 20 if oi < 50 else 10
    elif oi >= int(oi_cfg.get("strong") or 1000):
        score += 10

    if vol < int(vol_cfg.get("acceptable") or 20):
        reasons.append("low_volume")
        score -= 10
    elif vol >= int(vol_cfg.get("strong") or 100):
        score += 5

    ideal_min = int(dte_cfg.get("ideal_min") or 90)
    ideal_max = int(dte_cfg.get("ideal_max") or 180)
    avoid_below = int(dte_cfg.get("avoid_below") or 30)
    minimum = int(dte_cfg.get("minimum") or 60)

    if not skip_dte_penalty:
        if dte < avoid_below:
            reasons.append("too_short_dte")
            score -= 25
        elif dte < minimum:
            reasons.append("too_short_dte")
            score -= 10
        elif ideal_min <= dte <= ideal_max:
            score += 10
        elif dte > ideal_max + 60:
            reasons.append("too_long_dte")
            score -= 5
    elif ideal_min <= dte <= ideal_max:
        score += 5

    if strike and underlying:
        try:
            dist_pct = abs(float(strike) - float(underlying)) / float(underlying) * 100
            if dist_pct > float((cfg.get("strike_distance") or {}).get("max_otm_pct") or 25):
                reasons.append("too_far_otm")
                score -= 15
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    if contract.get("freshness_status") == "stale":
        reasons.append("stale_quote")
        score -= 15

    score = max(0.0, min(100.0, round(score, 1)))
    label = _liquidity_label(score, reasons)
    if not reasons:
        reasons.append("acceptable_liquidity")

    return {
        **contract,
        "liquidity_score": score,
        "liquidity_label": label,
        "liquidity_reasons": reasons,
        "research_only": True,
    }


def score_chain_liquidity(contracts: List[Dict[str, Any]], *, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    scored = [score_contract_liquidity(c, cfg=cfg) for c in contracts]
    labels = [s.get("liquidity_label") for s in scored]
    return {
        "contract_count": len(scored),
        "scored_contracts": scored,
        "high_liquidity_count": sum(1 for l in labels if l == "HIGH_LIQUIDITY"),
        "acceptable_count": sum(1 for l in labels if l == "ACCEPTABLE_LIQUIDITY"),
        "avoid_count": sum(1 for l in labels if l in ("AVOID_RESEARCH", "INSUFFICIENT_DATA", "THIN_LIQUIDITY")),
        "research_only": True,
    }


def _liquidity_label(score: float, reasons: List[str]) -> LiquidityLabel:
    if "missing_bid_ask" in reasons and score < 30:
        return "INSUFFICIENT_DATA"
    if score >= 75:
        return "HIGH_LIQUIDITY"
    if score >= 55:
        return "ACCEPTABLE_LIQUIDITY"
    if score >= 35:
        return "THIN_LIQUIDITY"
    return "AVOID_RESEARCH"
