"""Desk options intelligence: quote quality, model Greeks, breakeven and risk-neutral probabilities for one contract.

Reuses src/research/arca_options_brief (quote gate, Black-Scholes Greeks, debit-vertical pricing) without changing it.
Every model output is labelled MODEL. The risk-neutral probability of finishing in the money is not a forecast and
not evidence of an edge. Quotes must carry a source and a time; TradingView MCP values are never stored (DATA_POLICY.md).
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, Optional

from src.research import arca_options_brief as brief

MULTIPLIER = 100
MODEL_LABEL = "MODEL (Black-Scholes from the quoted IV; dividends ignored): not a forecast"
PROB_LABEL = "MODEL risk-neutral probability: not a forecast and not evidence of an edge"


def quote_quality(quote: Optional[Dict[str, Any]], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The existing fail-closed gate: VERIFIED_LIVE, CONDITIONAL, CLOSING_SNAPSHOT or REJECTED."""
    if quote and quote.get("source") in brief.NO_STORE_SOURCES:
        return {**brief.check_quote(quote, now=now), "storage": brief.NO_STORE_SOURCES[quote["source"]]}
    return brief.check_quote(quote, now=now)


def spread_pct_of_mid(bid: float, ask: float) -> Optional[float]:
    if not (isinstance(bid, (int, float)) and isinstance(ask, (int, float))) or not (0 < bid < ask):
        return None
    return round((ask - bid) / ((ask + bid) / 2) * 100, 2)


def greeks(spot: float, strike: float, days: float, iv: float, right: str, rate: float) -> Optional[Dict[str, Any]]:
    g = brief.bs_greeks(spot, strike, days, iv, right, rate)
    if g is None:
        return None
    return {**g, "theta_per_day_per_contract_usd": round(g["theta_per_day"] * MULTIPLIER, 2), "label": MODEL_LABEL}


def risk_neutral_itm_probability(spot: float, strike: float, days: float, iv: float, right: str, rate: float) -> Optional[Dict[str, Any]]:
    """N(d2) for a call, N(-d2) for a put, under the risk-neutral measure."""
    try:
        spot, strike, days, iv, rate = float(spot), float(strike), float(days), float(iv), float(rate)
    except (TypeError, ValueError):
        return None
    if not (spot > 0 and strike > 0 and days > 0 and 0.01 <= iv <= 5) or right not in ("call", "put"):
        return None
    t = days / 365.0
    d2 = (math.log(spot / strike) + (rate - iv * iv / 2) * t) / (iv * math.sqrt(t))
    cdf = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))  # noqa: E731
    p = cdf(d2) if right == "call" else cdf(-d2)
    return {"probability_itm_at_expiry": round(p, 4), "label": PROB_LABEL}


def long_option_profile(spot: float, strike: float, premium: float, right: str) -> Optional[Dict[str, Any]]:
    """Breakeven at expiry and the underlying move needed to reach it, for a long call or put bought at `premium`."""
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in (spot, strike, premium)) or right not in ("call", "put"):
        return None
    breakeven = strike + premium if right == "call" else strike - premium
    return {"breakeven_at_expiry": round(breakeven, 4), "move_to_breakeven_pct": round((breakeven / spot - 1) * 100, 2),
            "premium_at_risk_per_contract_usd": round(premium * MULTIPLIER, 2),
            "intrinsic_per_share": round(max(0.0, spot - strike) if right == "call" else max(0.0, strike - spot), 4)}


def debit_vertical(long_leg: Dict[str, Any], short_leg: Dict[str, Any], right: str) -> Dict[str, Any]:
    """Executable pricing (pay the long ask, receive the short bid) from the existing brief."""
    return brief.price_vertical(long_leg, short_leg, right)


def required_win_rate(avg_win_usd: float, avg_loss_usd: float) -> Optional[float]:
    """Break-even win rate for a given average win and loss (arithmetic, not a forecast)."""
    if not (avg_win_usd > 0 and avg_loss_usd > 0):
        return None
    return round(avg_loss_usd / (avg_win_usd + avg_loss_usd), 4)
