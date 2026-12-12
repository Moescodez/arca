"""TERMINAL-3 — options strategy match tied to underlying thesis."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.data.options_provider import load_options_config
from src.research.options_liquidity import score_contract_liquidity
from src.research.options_risk_research import compute_option_risk_research
from src.research.strategy_match_engine import evaluate_strategy_match

StrategyLabel = str  # STRONG_RESEARCH_MATCH | MODERATE_RESEARCH_MATCH | WEAK_RESEARCH_MATCH | NO_VALID_OPTIONS_RESEARCH

PASS_LIQUIDITY = frozenset({"HIGH_LIQUIDITY", "ACCEPTABLE_LIQUIDITY"})
BLOCK_LIQUIDITY = frozenset({"AVOID_RESEARCH", "INSUFFICIENT_DATA"})


def evaluate_options_strategy_match(
    record: Dict[str, Any],
    contracts: List[Dict[str, Any]],
    *,
    min_dte: int = 90,
    max_dte: int = 180,
) -> Dict[str, Any]:
    """Match underlying thesis to options research categories — no execution."""
    sym = str(record.get("ticker") or "").upper()
    cfg = load_options_config()
    underlying_match = evaluate_strategy_match(record)
    u_score = float(underlying_match.get("strategy_match_score") or 0)
    rp = record.get("risk_plan") or {}
    rp_type = str(rp.get("risk_plan_type") or rp.get("risk_label") or "")

    if u_score < 35 or underlying_match.get("strategy_confidence") == "NO_MATCH":
        return _blocked_payload(
            sym,
            "weak_underlying_thesis",
            underlying_match,
            suggested="watchlist_only",
            explanation="Underlying thesis too weak for options research — watchlist only.",
        )

    if not rp.get("target_price") and not rp.get("invalidation_price"):
        return _blocked_payload(
            sym,
            "no_valid_risk_plan",
            underlying_match,
            suggested="watchlist_only",
            explanation="No valid structural risk plan — options blocked pending manual review.",
            manual_review=True,
        )

    if not contracts:
        return _blocked_payload(
            sym,
            "no_options_data",
            underlying_match,
            suggested="watchlist_only",
            explanation="Options chain data not loaded — no contracts evaluated.",
        )

    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    bias = str(tech.get("technical_bias") or record.get("trade_bias") or "watch").lower()
    trend = str(record.get("trend") or "").lower()

    scored: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for raw in contracts:
        c = score_contract_liquidity(raw, cfg=cfg)
        dte = c.get("days_to_expiration") or 0
        if dte < min_dte or dte > max_dte:
            rejected.append({**c, "reject_reason": "DTE_outside_preference"})
            continue
        if c.get("liquidity_label") in BLOCK_LIQUIDITY:
            rejected.append({**c, "reject_reason": "poor_liquidity"})
            continue
        if "spread_too_wide" in (c.get("liquidity_reasons") or []):
            rejected.append({**c, "reject_reason": "wide_spread"})
            continue
        risk = compute_option_risk_research(c, record=record)
        if risk.get("earnings_before_expiration"):
            c["earnings_risk"] = True
        if risk.get("iv_risk") == "missing_iv":
            c["missing_iv"] = True
        match_score = _contract_match_score(c, u_score, bias, trend, risk)
        c["options_strategy_match_score"] = match_score
        c["risk_research"] = risk
        c["suggested_research_structure"] = _suggest_structure(bias, c.get("option_type"), match_score)
        scored.append(c)

    scored.sort(key=lambda x: -x.get("options_strategy_match_score", 0))
    best = scored[:10]
    score = round(sum(c.get("options_strategy_match_score", 0) for c in best[:3]) / max(len(best[:3]), 1), 1) if best else 0.0
    label = _strategy_label(score, cfg, bool(best))

    return {
        "ticker": sym,
        "options_strategy_match_score": score,
        "strategy_label": label,
        "underlying_strategy_match": underlying_match,
        "best_contracts_by_research_quality": best,
        "rejected_contracts_with_reasons": rejected[:20],
        "suggested_research_structure": _overall_structure(bias, label, best),
        "explanation": _explain(label, best, rejected, min_dte, max_dte),
        "manual_review_required": label != "STRONG_RESEARCH_MATCH" or any(c.get("missing_iv") for c in best),
        "preferred_dte_range": f"{min_dte}-{max_dte}",
        "historical_options_data_available": False,
        "underlying_strategy_win_rate": (record.get("analyst_reports") or {}).get("backtest", {}).get("historical_win_rate"),
        "option_DTE_fit": "ideal" if best and all(min_dte <= c.get("days_to_expiration", 0) <= max_dte for c in best[:3]) else "partial",
        "expiration_runway_fit": best[0].get("days_to_expiration") if best else None,
        "research_only": True,
    }


def _contract_match_score(c: Dict[str, Any], u_score: float, bias: str, trend: str, risk: Dict[str, Any]) -> float:
    score = u_score * 0.5
    liq = float(c.get("liquidity_score") or 0)
    score += liq * 0.35
    opt = str(c.get("option_type") or "").lower()
    if bias == "long" and opt == "call":
        score += 10
    elif bias == "short" and opt == "put":
        score += 10
    elif bias in ("watch", "neutral"):
        score += 2
    if c.get("liquidity_label") in PASS_LIQUIDITY:
        score += 5
    if risk.get("earnings_before_expiration"):
        score -= 8
    if risk.get("iv_risk") == "missing_iv":
        score -= 5
    return max(0.0, min(100.0, round(score, 1)))


def _suggest_structure(bias: str, opt_type: Optional[str], score: float) -> str:
    if score < 35:
        return "watchlist_only"
    opt = str(opt_type or "").lower()
    if bias == "long" and opt == "call":
        return "long_call_research"
    if bias == "short" and opt == "put":
        return "long_put_research"
    if bias == "long":
        return "debit_spread_research"
    if bias == "short":
        return "protective_put_research"
    return "watchlist_only"


def _overall_structure(bias: str, label: str, best: List[Dict[str, Any]]) -> str:
    if label == "NO_VALID_OPTIONS_RESEARCH" or not best:
        return "watchlist_only"
    return best[0].get("suggested_research_structure") or "watchlist_only"


def _strategy_label(score: float, cfg: Dict[str, Any], has_contracts: bool) -> StrategyLabel:
    if not has_contracts:
        return "NO_VALID_OPTIONS_RESEARCH"
    sc = cfg.get("scoring") or {}
    if score >= float(sc.get("strong_match_min") or 75):
        return "STRONG_RESEARCH_MATCH"
    if score >= float(sc.get("moderate_match_min") or 55):
        return "MODERATE_RESEARCH_MATCH"
    if score >= float(sc.get("weak_match_min") or 35):
        return "WEAK_RESEARCH_MATCH"
    return "NO_VALID_OPTIONS_RESEARCH"


def _blocked_payload(sym, reason, underlying_match, *, suggested, explanation, manual_review=False) -> Dict[str, Any]:
    return {
        "ticker": sym,
        "options_strategy_match_score": 0,
        "strategy_label": "NO_VALID_OPTIONS_RESEARCH",
        "blocker_reason": reason,
        "underlying_strategy_match": underlying_match,
        "best_contracts_by_research_quality": [],
        "rejected_contracts_with_reasons": [],
        "suggested_research_structure": suggested,
        "explanation": explanation,
        "manual_review_required": manual_review or True,
        "research_only": True,
    }


def _explain(label, best, rejected, min_dte, max_dte) -> str:
    parts = [f"Preferred DTE {min_dte}-{max_dte} days."]
    if best:
        parts.append(f"Top contract liquidity: {best[0].get('liquidity_label')}.")
    if rejected:
        parts.append(f"{len(rejected)} contracts rejected (liquidity/DTE/spread).")
    parts.append("Research-only — manual review required.")
    return " ".join(parts)
