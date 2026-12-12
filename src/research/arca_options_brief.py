"""ARCA OPTIONS weekly brief: the owner's 19-field recommendation structure, a fail-closed contract-quote gate, rendering.

Research output for the owner's own review, not personalized financial advice and not an order. Nothing here trades.
Rules enforced (ARCA master directive, 2026-11-13):
- contract fields (expiration/strike, spread/liquidity, IV/Greeks, premium at risk) only from a recorded quote with a source
  and a fetch time; without one the idea is UNDERLYING_ONLY and must say which options data is missing;
- a fetch time is not a quote time: only a per-contract observation time from a real-time feed can be VERIFIED_LIVE;
  untimed or delayed quotes are CONDITIONAL (fresh broker-side quote before entry); closed-market quotes are CLOSING_SNAPSHOT;
- crossed, locked or one-sided quotes, wide spreads and thin open interest are rejected, never repaired;
- tactical ideas must carry a SPECULATIVE or HIGH RISK label; every idea states its NO TRADE conditions;
- values from sources whose terms bar storage (TradingView MCP Policies section 27.3) are redacted from stored copies.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.data.options_provider import us_options_session_open

FIELDS = (
    ("ticker_company", "Ticker and company"),
    ("thesis", "Bullish or bearish thesis"),
    ("price_timestamp", "Current market price and timestamp"),
    ("catalyst", "Main catalyst"),
    ("technical_evidence", "Technical evidence"),
    ("fundamental_evidence", "Fundamental evidence"),
    ("entry_condition", "Entry condition"),
    ("invalidation", "Invalidation level"),
    ("holding_period", "Intended holding period"),
    ("structure", "Proposed call, put or defined-risk structure"),
    ("expiration_strike", "Expiration and strike"),
    ("spread_liquidity", "Bid/ask spread and liquidity"),
    ("iv_greeks", "Implied volatility and Greeks"),
    ("premium_at_risk", "Estimated premium at risk"),
    ("scenarios", "Upside and downside scenarios"),
    ("target_exit", "Target and exit conditions"),
    ("key_risks", "Key risks"),
    ("evidence_confidence", "Evidence and confidence classification"),
    ("no_trade_conditions", "Conditions for NO TRADE"),
)
CONTRACT_FIELDS = ("expiration_strike", "spread_liquidity", "iv_greeks", "premium_at_risk")
HORIZONS = ("tactical", "swing", "long_term")
EVIDENCE = ("UNDERLYING_ONLY", "DISCRETIONARY_UNVALIDATED", "RULE_SCREEN_UNTESTED", "ARCA_TESTED_DEVELOPMENT", "INDEPENDENTLY_VALIDATED")
NO_STORE_SOURCES = {"tradingview_mcp": "TradingView MCP Policies section 27.3: shown in session, not stored"}
GATE = {"max_spread_pct_of_mid": 10.0, "min_open_interest": 100, "max_quote_age_minutes": 20}
BROKER_QUOTE_REQUIRED = "conditional: a fresh broker-side quote is required before entry"


def _time(value: Any) -> Optional[datetime]:
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return stamp if stamp.tzinfo else None
    except (TypeError, ValueError):
        return None


def check_quote(quote: Optional[Dict[str, Any]], *, now: Optional[datetime] = None, gate: Dict[str, float] = GATE) -> Dict[str, Any]:
    """VERIFIED_LIVE, CONDITIONAL, CLOSING_SNAPSHOT or REJECTED, with reasons. Fails closed on anything missing.

    VERIFIED_LIVE needs a per-contract observation time (`quote_time`) inside the session and within the age limit, and a
    feed stated as real-time (`feed_delay_seconds == 0`). A quote with no observation time, or from a delayed or
    unstated-delay feed, is at most CONDITIONAL: a fresh broker-side quote is required before entry. A fetch during market
    hours proves nothing about when the bid/ask was observed.
    """
    if not quote:
        return {"status": "REJECTED", "reasons": ["no contract quote recorded"]}
    now = now or datetime.now(timezone.utc)
    reasons: List[str] = []
    for key in ("contract", "source", "fetched_at", "bid", "ask"):
        if quote.get(key) in (None, ""):
            reasons.append(f"missing {key}")
    fetched = _time(quote.get("fetched_at"))
    if quote.get("fetched_at") and fetched is None:
        reasons.append("fetched_at must be an ISO time with a UTC offset")
    bid, ask = quote.get("bid"), quote.get("ask")
    if isinstance(bid, (int, float)) and isinstance(ask, (int, float)):
        if bid != bid or ask != ask or bid in (float("inf"), float("-inf")) or ask in (float("inf"), float("-inf")):
            reasons.append("one-sided or zero quote (non-finite bid or ask)")  # NaN compares false everywhere: catch it first
        elif bid <= 0 or ask <= 0:
            reasons.append("one-sided or zero quote")
        elif bid > ask:
            reasons.append("crossed quote (bid above ask): not a coherent market")
        elif bid == ask:
            reasons.append("locked quote (bid equals ask)")
        else:
            spread = (ask - bid) / ((ask + bid) / 2) * 100
            if spread > gate["max_spread_pct_of_mid"]:
                reasons.append(f"spread {spread:.1f}% of mid exceeds {gate['max_spread_pct_of_mid']:.0f}%")
    oi = quote.get("open_interest")
    if oi is None:
        reasons.append("open interest not provided by source")
    elif oi < gate["min_open_interest"]:
        reasons.append(f"open interest {oi} below {gate['min_open_interest']}")
    observed = _time(quote.get("quote_time"))
    if quote.get("quote_time") and observed is None:
        reasons.append("quote_time must be an ISO time with a UTC offset")
    if reasons:
        return {"status": "REJECTED", "reasons": reasons}
    # The market-data observation time decides freshness; the API fetch time never does.
    if not us_options_session_open(observed or fetched):
        return {"status": "CLOSING_SNAPSHOT", "reasons": [("observed" if observed else "fetched") + " while the market was closed: re-quote in session before any entry"]}
    if observed is None:
        return {"status": "CONDITIONAL", "reasons": [BROKER_QUOTE_REQUIRED + ": the source gives no per-contract bid/ask timestamp, only the API fetch time"]}
    age = (now - observed).total_seconds() / 60
    if age > gate["max_quote_age_minutes"]:
        return {"status": "REJECTED", "reasons": [f"quote was observed {age:.0f} minutes ago (limit {gate['max_quote_age_minutes']})"]}
    delay = quote.get("feed_delay_seconds")
    if not isinstance(delay, (int, float)) or delay != 0:
        return {"status": "CONDITIONAL", "reasons": [BROKER_QUOTE_REQUIRED + (": the feed is delayed" if isinstance(delay, (int, float)) else ": the feed's delay is not stated")]}
    return {"status": "VERIFIED_LIVE", "reasons": []}


def validate_idea(idea: Dict[str, Any], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Classify one idea: CONTRACT_CANDIDATE, CONDITIONAL (re-quote), UNDERLYING_ONLY, NO_TRADE or INCOMPLETE."""
    problems = [f"field {i} ({label}) is empty" for i, (key, label) in enumerate(FIELDS, 1) if not str(idea.get(key) or "").strip()]
    if idea.get("horizon") not in HORIZONS:
        problems.append(f"horizon must be one of {HORIZONS}")
    if idea.get("horizon") == "tactical" and idea.get("risk_label") not in ("SPECULATIVE", "HIGH RISK"):
        problems.append("tactical ideas must be labelled SPECULATIVE or HIGH RISK")
    if not str(idea.get("evidence_confidence") or "").startswith(EVIDENCE):
        problems.append(f"evidence_confidence must start with one of {EVIDENCE}")
    price = idea.get("price_timestamp")
    if not (isinstance(price, dict) and price.get("price") is not None and _time(price.get("timestamp")) and price.get("source")):
        problems.append("field 3 needs price, source and an ISO timestamp with offset")
    if problems:
        return {"verdict": "INCOMPLETE", "problems": problems, "quote_check": None}
    if idea.get("decision") == "NO_TRADE":
        return {"verdict": "NO_TRADE", "problems": [], "quote_check": None}
    quote = check_quote(idea.get("quote"), now=now)
    if idea.get("quote") is None:
        missing = [k for k in CONTRACT_FIELDS if not str(idea.get(k)).startswith("NOT AVAILABLE")]
        if missing:
            return {"verdict": "INCOMPLETE", "problems": [f"{k} must start 'NOT AVAILABLE:' without a quote" for k in missing], "quote_check": quote}
        return {"verdict": "UNDERLYING_ONLY", "problems": [], "quote_check": quote}
    verdict = {"VERIFIED_LIVE": "CONTRACT_CANDIDATE", "CONDITIONAL": "CONDITIONAL", "CLOSING_SNAPSHOT": "CONDITIONAL",
               "REJECTED": "UNDERLYING_ONLY"}[quote["status"]]
    return {"verdict": verdict, "problems": [], "quote_check": quote}


MULTIPLIER = 100


def price_vertical(long_leg: Dict[str, Any], short_leg: Dict[str, Any], right: str) -> Dict[str, Any]:
    """Debit vertical priced as it would execute: pay the long leg's ask, receive the short leg's bid.

    The mid debit is shown only as an optimistic reference. Immediate exit value is long bid minus short ask.
    """
    if right not in ("call", "put"):
        raise ValueError("right must be call or put")
    for leg in (long_leg, short_leg):
        bid, ask = leg.get("bid"), leg.get("ask")
        if not all(isinstance(v, (int, float)) and v == v for v in (bid, ask)) or bid <= 0 or ask <= 0 or bid > ask:
            return {"status": "UNPRICEABLE", "reason": f"{leg.get('contract') or leg.get('strike')}: no usable two-sided quote"}
    k_long, k_short = float(long_leg["strike"]), float(short_leg["strike"])
    if (right == "call" and not k_short > k_long) or (right == "put" and not k_short < k_long):
        raise ValueError("debit vertical: the short strike must be further out of the money than the long strike")
    width = abs(k_short - k_long)
    natural = long_leg["ask"] - short_leg["bid"]
    mid = (long_leg["bid"] + long_leg["ask"]) / 2 - (short_leg["bid"] + short_leg["ask"]) / 2
    out = {"status": "PRICED", "right": right, "width": round(width, 4), "natural_debit": round(natural, 4),
           "mid_debit_reference": round(mid, 4), "max_loss_usd": round(natural * MULTIPLIER, 2),
           "max_gain_usd": round((width - natural) * MULTIPLIER, 2),
           "breakeven": round(k_long + natural if right == "call" else k_long - natural, 4),
           "debit_pct_of_width": round(natural / width * 100, 1) if width else None,
           "immediate_exit_value": round(long_leg["bid"] - short_leg["ask"], 4)}
    if natural <= 0 or natural >= width:
        out["status"] = "NOT_EXECUTABLE_ECONOMICS"
        out["reason"] = "the executable debit is outside (0, width): the quotes cannot both be real and simultaneous"
    return out


def bs_greeks(spot: float, strike: float, days: float, iv: float, right: str, rate: float) -> Optional[Dict[str, Any]]:
    """Black-Scholes Greeks from the source's IV. A model output, labelled as such; dividends ignored. None if inputs are unusable."""
    import math
    try:
        spot, strike, days, iv, rate = float(spot), float(strike), float(days), float(iv), float(rate)
    except (TypeError, ValueError):
        return None
    if not (spot > 0 and strike > 0 and days > 0 and 0.01 <= iv <= 5) or right not in ("call", "put"):
        return None
    t = days / 365.0
    sd = iv * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * t) / sd
    d2 = d1 - sd
    cdf = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))  # noqa: E731
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    disc = math.exp(-rate * t)
    if right == "call":
        delta, theta = cdf(d1), (-spot * pdf * iv / (2 * math.sqrt(t)) - rate * strike * disc * cdf(d2)) / 365
    else:
        delta, theta = cdf(d1) - 1, (-spot * pdf * iv / (2 * math.sqrt(t)) + rate * strike * disc * cdf(-d2)) / 365
    return {"delta": round(delta, 4), "gamma": round(pdf / (spot * sd), 6), "theta_per_day": round(theta, 4),
            "vega_per_vol_point": round(spot * pdf * math.sqrt(t) / 100, 4), "rate": rate,
            "source": "black_scholes_from_source_iv (model; dividends ignored)"}


def _show(value: Any, *, stored: bool) -> str:
    if isinstance(value, dict) and "value" in value and "source" in value:
        if stored and value["source"] in NO_STORE_SOURCES:
            return f"[{NO_STORE_SOURCES[value['source']]}]"
        return f"{value['value']} ({value['source']})"
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_show(v, stored=stored)}" for k, v in value.items())
    if isinstance(value, list):
        return "; ".join(_show(v, stored=stored) for v in value)
    return str(value)


def render(brief: Dict[str, Any], *, now: Optional[datetime] = None, stored: bool = True) -> str:
    """Markdown. `stored=True` redacts values from sources whose terms bar storage."""
    lines = [f"# {brief['title']}", "", brief.get("preamble", ""), ""]
    for section in brief.get("sections", []):
        lines += [f"## {section['heading']}", "", section["body"], ""]
    ideas = brief.get("ideas", [])
    counts: Dict[str, int] = {}
    for n, idea in enumerate(ideas, 1):
        result = validate_idea(idea, now=now)
        counts[result["verdict"]] = counts.get(result["verdict"], 0) + 1
        label = f" · {idea['risk_label']}" if idea.get("risk_label") else ""
        lines += [f"## {n}. {_show(idea.get('ticker_company'), stored=stored)} — {idea.get('horizon')}{label} — **{result['verdict']}**", ""]
        if result["quote_check"] and result["quote_check"]["reasons"]:
            lines += [f"Quote gate: {result['quote_check']['status']}: " + "; ".join(result["quote_check"]["reasons"]), ""]
        if result["problems"]:
            lines += ["Problems: " + "; ".join(result["problems"]), ""]
        for i, (key, label_) in enumerate(FIELDS, 1):
            lines.append(f"{i}. **{label_}:** {_show(idea.get(key), stored=stored)}")
        lines.append("")
    lines += ["## Verdict count", "", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no ideas", ""]
    return "\n".join(lines).rstrip() + "\n"
