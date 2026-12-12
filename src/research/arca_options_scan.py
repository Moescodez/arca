"""ARCA OPTIONS scan and prospective idea journal (research only; no orders).

Scan (rules `arca_options_scan_v1`, fixed before any outcome is seen):
1. Underlying context from Yahoo daily closes: 50/200-day averages, RSI14, 1- and 3-month returns, 3-month relative
   strength against SPY, 20-day realised volatility.
2. Direction: bullish when close > SMA50 > SMA200 and 3-month relative strength > 0; bearish when close < SMA50 < SMA200
   and relative strength < 0; otherwise no thesis. RSI14 above 75 (bullish) or below 25 (bearish) means WAIT (extended).
3. Structure per horizon: a debit vertical in the trend direction. Expiry nearest the horizon's target inside its window
   (tactical 21-45 days, swing 90-200 with the owner's three-month-plus default, long-term 200-450). Long leg at the strike
   nearest the money; short leg nearest spot +/- 0.75 x 20-day volatility x sqrt(days/365).
4. Each leg passes the fail-closed quote gate (`arca_options_brief.check_quote`). The spread is priced as it would execute
   (pay the long ask, receive the short bid). An executable debit above 60% of the strike width is rejected.
5. QUALIFIED needs both legs VERIFIED_LIVE (a per-contract observation time in session, within the age limit, from a
   real-time feed), a priced spread and a non-extended trend. Yahoo gives no observation time, so its contracts are at most
   CONDITIONAL: a fresh broker-side quote is required before entry. A payoff-ratio ranking is not a probability of profit.

Journal: every QUALIFIED idea is appended, hash-chained like `src/learning/journal_scoring.py`, with its predefined
evaluation method. Ideas are never removed or edited; marks and closes are later rows.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.data.options_provider import fetch_options_chain, us_options_session_open
from src.research.arca_options_brief import bs_greeks, check_quote, price_vertical

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE = ("XLV", "NVDA", "SPY", "QQQ", "AMD", "PLTR")
BENCHMARK = "SPY"
RULES_VERSION = "arca_options_scan_v1"
HORIZONS = {
    "tactical": {"dte": (21, 45), "target_dte": 30, "risk_label": "SPECULATIVE"},
    "swing": {"dte": (90, 200), "target_dte": 120, "risk_label": None},
    "long_term": {"dte": (200, 450), "target_dte": 300, "risk_label": None},
}
# Rules v2 (owner, 2026-11-20): the owner's three-month-plus expiration preference as a hard rule. The tactical horizon
# (21-45 days) is dropped and no idea with fewer than 90 days to expiration may be journaled. Everything else is v1.
RULES_VERSION_V2 = "arca_options_scan_v2"
MIN_DTE_V2 = 90
HORIZONS_V2 = {k: v for k, v in HORIZONS.items() if k != "tactical"}
RULES = {"rsi_extended_bullish": 75.0, "rsi_extended_bearish": 25.0, "short_strike_sigma": 0.75,
         "max_debit_pct_of_width": 60.0, "min_history_days": 210, "max_ideas_ranked": 5}
JOURNAL = ROOT / "data/journal/arca_options_ideas.jsonl"
SCANS = ROOT / "reports/arca_options/scans"
EVALUATION_METHOD = {
    "version": "arca_options_eval_v1",
    "entry": "natural debit at publication: long-leg ask minus short-leg bid, from the gated quotes recorded in the idea",
    "exit_rules_first_hit": [
        "target: executable exit value (long bid - short ask) at or above 75% of the strike width",
        "invalidation: an underlying daily close beyond the invalidation level recorded at publication",
        "time: 21 calendar days before expiration, at the executable exit value",
        "if no gated two-sided quote exists on the exit day, the next session's first gated quote; at expiry, intrinsic value",
    ],
    "metrics": ["P&L per spread = (exit value - entry debit) x 100", "R = P&L / (entry debit x 100)",
                "underlying return publication close -> exit close, and SPY over the same dates",
                "direction hit = underlying return has the thesis sign (stock direction scored separately from option P&L)"],
    "counting": "every QUALIFIED idea is scored, win or lose; nothing is removed; non-qualified published ideas are recorded, not scored",
}


# ----------------------------------------------------------------------------------------------- market context
def _yahoo_closes(ticker: str):
    import yfinance as yf
    return yf.Ticker(ticker).history(period="2y", auto_adjust=False)["Close"].dropna()


def _yahoo_rate() -> Tuple[float, str]:
    try:
        value = float(_yahoo_closes("^IRX").iloc[-1]) / 100
        if 0 <= value < 0.25:
            return value, "Yahoo ^IRX 13-week T-bill yield"
    except Exception:
        pass
    return 0.04, "assumed 4% (^IRX unavailable)"


def _yahoo_next_earnings(ticker: str) -> Optional[str]:
    try:
        import yfinance as yf
        cal = yf.Ticker(ticker).calendar
        dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if dates:
            return str(dates[0])[:10]
    except Exception:
        pass
    return None


def _rsi(closes, n: int = 14) -> float:
    d = closes.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    return 100.0 if dn == 0 else float(100 - 100 / (1 + up / dn))


def underlying_context(ticker: str, closes, benchmark) -> Dict[str, Any]:
    if closes is None or len(closes) == 0:
        return {"ticker": ticker, "error": "history unavailable: the provider returned no daily closes"}
    if benchmark is None or len(benchmark) < 64:
        return {"ticker": ticker, "error": "benchmark (SPY) history unavailable: relative strength cannot be computed"}
    if len(closes) < RULES["min_history_days"]:
        return {"ticker": ticker, "error": f"only {len(closes)} daily closes (rule needs {RULES['min_history_days']})"}
    c = float(closes.iloc[-1])
    ret = lambda s, n: float(s.iloc[-1] / s.iloc[-1 - n] - 1) * 100  # noqa: E731
    r3 = ret(closes, 63)
    rs = r3 if ticker == BENCHMARK else r3 - ret(benchmark, 63)
    logr = (closes / closes.shift(1)).apply(math.log).dropna()
    return {"ticker": ticker, "last_date": str(closes.index[-1])[:10], "close": round(c, 4),
            "sma20": round(float(closes.iloc[-20:].mean()), 4), "sma50": round(float(closes.iloc[-50:].mean()), 4),
            "sma200": round(float(closes.iloc[-200:].mean()), 4), "rsi14": round(_rsi(closes), 1),
            "ret_1m_pct": round(ret(closes, 21), 2), "ret_3m_pct": round(r3, 2), "rs_3m_vs_spy_pct": round(rs, 2),
            "rv20_ann": round(float(logr.iloc[-20:].std() * math.sqrt(252)), 4), "source": "Yahoo daily closes"}


def direction(ctx: Dict[str, Any]) -> Dict[str, Any]:
    if ctx.get("error"):
        return {"direction": None, "wait": False, "reason": ctx["error"]}
    c, s50, s200, rs, rsi = ctx["close"], ctx["sma50"], ctx["sma200"], ctx["rs_3m_vs_spy_pct"], ctx["rsi14"]
    if c > s50 > s200 and rs > 0:
        side, extended = "bullish", rsi > RULES["rsi_extended_bullish"]
    elif c < s50 < s200 and rs < 0:
        side, extended = "bearish", rsi < RULES["rsi_extended_bearish"]
    else:
        return {"direction": None, "wait": False,
                "reason": "no aligned trend: close, 50-day and 200-day averages and 3-month relative strength disagree"}
    reason = f"{side}: close {c} vs SMA50 {s50} vs SMA200 {s200}; 3-month relative strength {rs:+.2f}%"
    if extended:
        reason += f"; RSI14 {rsi} is extended, so WAIT"
    return {"direction": side, "wait": extended, "reason": reason}


# --------------------------------------------------------------------------------------------- contract selection
def _leg_quote(c: Dict[str, Any]) -> Dict[str, Any]:
    return {"contract": c.get("contract_symbol"), "source": c.get("source"), "fetched_at": c.get("fetched_at") or c.get("source_timestamp"),
            "quote_time": c.get("quote_time"), "feed_delay_seconds": c.get("feed_delay_seconds"),
            "bid": c.get("bid"), "ask": c.get("ask"), "open_interest": c.get("open_interest")}


def build_vertical(contracts: List[Dict[str, Any]], ctx: Dict[str, Any], side: str, horizon: str, *,
                   now: datetime, rate: float, wait: bool = False, next_earnings: Optional[str] = None,
                   spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    spec = spec or HORIZONS[horizon]
    right = "call" if side == "bullish" else "put"
    lo, hi = spec["dte"]
    pool = [c for c in contracts if c.get("option_type") == right and lo <= (c.get("days_to_expiration") or -1) <= hi
            and isinstance(c.get("strike"), (int, float))]
    if not pool:
        return {"horizon": horizon, "verdict": "NO_CONTRACTS", "reasons": [f"no {right} expiries between {lo} and {hi} days"]}
    expiry = min({c["expiration"] for c in pool}, key=lambda e: (abs(next(c["days_to_expiration"] for c in pool if c["expiration"] == e) - spec["target_dte"]), e))
    legs = [c for c in pool if c["expiration"] == expiry]
    dte = legs[0]["days_to_expiration"]
    spot = ctx["close"]
    long_leg = min(legs, key=lambda c: (abs(c["strike"] - spot), c["strike"]))
    move = RULES["short_strike_sigma"] * ctx["rv20_ann"] * math.sqrt(dte / 365) * spot
    beyond = [c for c in legs if (c["strike"] > long_leg["strike"] if right == "call" else c["strike"] < long_leg["strike"])]
    if not beyond:
        return {"horizon": horizon, "verdict": "NO_CONTRACTS", "reasons": ["no strike beyond the long leg for a vertical"]}
    target = long_leg["strike"] + move if right == "call" else long_leg["strike"] - move
    short_leg = min(beyond, key=lambda c: (abs(c["strike"] - target), c["strike"]))
    gates = {"long": check_quote(_leg_quote(long_leg), now=now), "short": check_quote(_leg_quote(short_leg), now=now)}
    pricing = price_vertical(long_leg, short_leg, right)
    greeks = {name: bs_greeks(spot, leg["strike"], dte, leg.get("implied_volatility"), right, rate)
              for name, leg in (("long", long_leg), ("short", short_leg))}
    reasons: List[str] = []
    for name, g in gates.items():
        if g["status"] == "REJECTED":
            reasons += [f"{name} leg: {r}" for r in g["reasons"]]
    if pricing["status"] != "PRICED":
        reasons.append("pricing: " + pricing.get("reason", pricing["status"]))
    elif pricing["debit_pct_of_width"] > RULES["max_debit_pct_of_width"]:
        reasons.append(f"executable debit is {pricing['debit_pct_of_width']}% of width (limit {RULES['max_debit_pct_of_width']:.0f}%): payoff too thin")
    if reasons:
        verdict = "REJECTED"
    elif wait:
        verdict, reasons = "WAIT", ["trend is extended (RSI rule)"]
    elif any(g["status"] in ("CLOSING_SNAPSHOT", "CONDITIONAL") for g in gates.values()):
        # Untimed, delayed or closed-market quotes: never executable as shown; a broker-side quote decides entry.
        verdict = "CONDITIONAL"
        reasons = list(dict.fromkeys(r for g in gates.values() for r in g["reasons"]))
    else:
        verdict = "QUALIFIED"  # both legs VERIFIED_LIVE: observed in session, within the age limit, real-time feed
    events = [f"earnings {next_earnings} before expiry {expiry}"] if next_earnings and next_earnings <= expiry else []
    return {"horizon": horizon, "risk_label": spec["risk_label"], "verdict": verdict, "reasons": reasons, "right": right,
            "structure": f"{right} debit vertical", "expiration": expiry, "days_to_expiration": dte,
            "long": {k: long_leg.get(k) for k in ("contract_symbol", "strike", "bid", "ask", "volume", "open_interest",
                                                  "implied_volatility", "last_trade_time", "fetched_at", "quote_flags")},
            "short": {k: short_leg.get(k) for k in ("contract_symbol", "strike", "bid", "ask", "volume", "open_interest",
                                                    "implied_volatility", "last_trade_time", "fetched_at", "quote_flags")},
            "gates": gates, "pricing": pricing, "model_greeks": greeks, "event_risk": events,
            "invalidation": {"rule": "daily close beyond the 50-day average at publication", "level": ctx["sma50"]},
            "payoff_ratio": round(pricing["max_gain_usd"] / pricing["max_loss_usd"], 3)
            if pricing.get("status") == "PRICED" and pricing["max_loss_usd"] > 0 else None}


# --------------------------------------------------------------------------------------------------------- scan
def run_scan(tickers=UNIVERSE, *, now: Optional[datetime] = None, chain_fn: Callable = fetch_options_chain,
             history_fn: Callable = _yahoo_closes, rate_fn: Callable = _yahoo_rate,
             earnings_fn: Callable = _yahoo_next_earnings, horizons: Optional[Dict[str, Dict[str, Any]]] = None,
             rules_version: str = RULES_VERSION) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    hz = horizons or HORIZONS
    live = us_options_session_open(now)
    rate, rate_source = rate_fn()
    benchmark = history_fn(BENCHMARK)
    scan = {"kind": "ARCA OPTIONS SCAN (research only; no orders)", "rules_version": rules_version, "rules": RULES,
            "horizons": hz, "generated_at": now.isoformat(), "market_session": "open" if live else "closed",
            "mode": "LIVE" if live else "PREPARATORY: market closed, so no quote can be verified and nothing qualifies",
            "rate": {"value": rate, "source": rate_source}, "tickers": {}}
    for ticker in dict.fromkeys(t.upper() for t in tickers):
        try:
            closes = benchmark if ticker == BENCHMARK else history_fn(ticker)
            ctx = underlying_context(ticker, closes, benchmark)
        except Exception as exc:  # a data failure is reported, never filled in
            ctx = {"ticker": ticker, "error": f"history unavailable: {str(exc)[:120]}"}
        d = direction(ctx)
        row: Dict[str, Any] = {"context": ctx, "direction": d, "ideas": {}}
        if d["direction"]:
            chain = chain_fn(ticker, min_dte=min(h["dte"][0] for h in hz.values()), max_dte=max(h["dte"][1] for h in hz.values()))
            row["chain"] = {k: chain.get(k) for k in ("provider_status", "source", "source_timestamp", "contract_count", "message")}
            contracts = chain.get("contracts") or []
            earnings = earnings_fn(ticker)
            row["next_earnings"] = earnings
            for horizon in hz:
                row["ideas"][horizon] = (build_vertical(contracts, ctx, d["direction"], horizon, now=now, rate=rate, wait=d["wait"],
                                                        next_earnings=earnings, spec=hz[horizon])
                                         if contracts else {"horizon": horizon, "verdict": "NO_CHAIN", "reasons": [chain.get("message") or chain.get("provider_status") or "no contracts"]})
        scan["tickers"][ticker] = row
    ranked = [(t, h, i) for t, row in scan["tickers"].items() for h, i in row["ideas"].items() if i.get("verdict") == "QUALIFIED"]
    ranked.sort(key=lambda x: -(x[2].get("payoff_ratio") or 0))
    scan["qualified_ranked"] = [{"ticker": t, "horizon": h, "payoff_ratio": i["payoff_ratio"], "note": "payoff ratio is a ranking, not a probability"}
                                for t, h, i in ranked[: RULES["max_ideas_ranked"]]]
    scan["verdict_counts"] = {}
    for row in scan["tickers"].values():
        for i in row["ideas"].values():
            scan["verdict_counts"][i["verdict"]] = scan["verdict_counts"].get(i["verdict"], 0) + 1
    return scan


def write_scan(scan: Dict[str, Any], destination: Path = SCANS) -> Path:
    from src.research import storage_guard
    storage_guard.check(.05, destination=destination)
    body = json.dumps(scan, indent=1, default=str) + "\n"
    stamp = scan["generated_at"].replace(":", "").replace("-", "")[:15]
    target = destination / f"SCAN-{stamp}-{hashlib.sha256(body.encode()).hexdigest()[:12]}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as fh:
        fh.write(body)
    return target


# ------------------------------------------------------------------------------------------------------ journal
def _append(entry: Dict[str, Any], path: Path) -> Dict[str, Any]:
    """Same chain as journal_scoring._append_jsonl: each row carries the hash of every byte before it."""
    prev = path.read_bytes() if path.exists() else b""
    if prev and not prev.endswith(b"\n"):
        raise ValueError("journal does not end with a newline; refusing to append")
    entry = {**entry, "chain": {"prev_rows": prev.count(b"\n"), "prev_file_sha256": hashlib.sha256(prev).hexdigest()}}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
    return entry


def verify_journal(path: Path = JOURNAL) -> Dict[str, Any]:
    from src.learning.journal_scoring import verify_chain
    return verify_chain(path)


def journal_qualified(scan: Dict[str, Any], *, path: Path = JOURNAL) -> List[Dict[str, Any]]:
    """Append every QUALIFIED and CONDITIONAL idea of a live scan. Refuses a preparatory scan.

    Only QUALIFIED rows (both legs VERIFIED_LIVE) count as verified predictions. CONDITIONAL rows are recorded so that
    nothing published disappears, but they need a broker-side quote and never count (see `verified_predictions`).
    """
    if scan.get("market_session") != "open":
        raise ValueError("refused: only a live-session scan can publish qualified ideas")
    version = scan.get("rules_version", RULES_VERSION)
    written = []
    for ticker, row in scan["tickers"].items():
        for horizon, idea in row["ideas"].items():
            if idea.get("verdict") not in ("QUALIFIED", "CONDITIONAL"):
                continue
            kind = idea["verdict"]
            if version == RULES_VERSION_V2 and (idea.get("days_to_expiration") or 0) < MIN_DTE_V2:
                raise ValueError(f"refused: {ticker} {horizon} expires in {idea.get('days_to_expiration')} days; "
                                 f"{RULES_VERSION_V2} journals only {MIN_DTE_V2}+ days")
            entry = {"schema": "arca.options.idea.v1", "kind": kind, "counts_as_verified_prediction": kind == "QUALIFIED",
                     "idea_id": f"{ticker}-{horizon}-{scan['generated_at']}",
                     "published_at": scan["generated_at"], "ticker": ticker, "horizon": horizon,
                     "thesis": row["direction"]["reason"], "underlying_price": row["context"]["close"],
                     "underlying_price_date": row["context"]["last_date"], "idea": idea,
                     "entry": {"natural_debit": idea["pricing"]["natural_debit"], "premium_at_risk_usd": idea["pricing"]["max_loss_usd"]},
                     "target": {"exit_value_at_or_above": round(0.75 * idea["pricing"]["width"], 4)},
                     "invalidation": idea["invalidation"], "evidence": "RULE_SCREEN_UNTESTED: trend and relative-strength rule; no ARCA backtest",
                     "rules_version": version, "evaluation_method": EVALUATION_METHOD}
            written.append(_append(entry, path))
    return written


def verified_predictions(path: Path = JOURNAL) -> List[Dict[str, Any]]:
    """The only rows that count as prospectively verified options predictions: kind QUALIFIED with the flag set.

    PUBLISHED_NOT_QUALIFIED rows (e.g. the two ideas of the 2026-11-13 brief) and CONDITIONAL rows never count.
    """
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("kind") == "QUALIFIED" and r.get("counts_as_verified_prediction") is True]


def journal_published(idea: Dict[str, Any], *, path: Path = JOURNAL) -> Dict[str, Any]:
    """Record a published idea that did not qualify (kept for the record, never scored)."""
    for key in ("ticker", "published_at", "verdict", "reason"):
        if not idea.get(key):
            raise ValueError(f"published idea needs {key}")
    return _append({"schema": "arca.options.idea.v1", "kind": "PUBLISHED_NOT_QUALIFIED", **idea}, path)


def exit_decision(idea_row: Dict[str, Any], *, exit_value: Optional[float], underlying_close: Optional[float],
                  today: date) -> Optional[str]:
    """Apply the predefined exit rules (first hit wins). Returns the rule name or None."""
    idea = idea_row["idea"]
    level, right = idea["invalidation"]["level"], idea["right"]
    if underlying_close is not None and ((right == "call" and underlying_close < level) or (right == "put" and underlying_close > level)):
        return "invalidation"
    if exit_value is not None and exit_value >= idea_row["target"]["exit_value_at_or_above"]:
        return "target"
    if (date.fromisoformat(idea["expiration"]) - today).days <= 21:
        return "time"
    return None


def outcome(idea_row: Dict[str, Any], exit_value: float) -> Dict[str, Any]:
    debit = idea_row["entry"]["natural_debit"]
    pnl = (exit_value - debit) * 100
    return {"exit_value": exit_value, "pnl_usd_per_spread": round(pnl, 2), "r_multiple": round(pnl / (debit * 100), 3)}
