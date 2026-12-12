"""ThesisIQ market movers — live benchmark quotes and rules-only macro read."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from configs.settings import MARKET_MOVERS

CACHE_TTL_SECONDS = 600  # 10 minutes

_FORBIDDEN_SUMMARY_PATTERNS = (
    re.compile(r"\bbuy\b", re.I),
    re.compile(r"\bsell\b", re.I),
    re.compile(r"\btrade now\b", re.I),
    re.compile(r"\bmust enter\b", re.I),
    re.compile(r"\bguaranteed\b", re.I),
)

_cache_payload: Optional[Dict[str, Any]] = None
_cache_time: float = 0.0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _mover_by_symbol(movers: List[Dict[str, Any]], symbol: str) -> Optional[Dict[str, Any]]:
    sym = symbol.upper()
    for row in movers:
        if str(row.get("symbol") or "").upper() == sym:
            return row
    return None


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def _format_price(symbol: str, price: Optional[float]) -> Optional[str]:
    if price is None:
        return None
    if symbol.upper() == "BTC-USD":
        return f"{price:,.0f}" if price >= 1000 else f"{price:.2f}"
    if symbol.startswith("^") or symbol.upper() == "VIX":
        return f"{price:.2f}"
    return f"{price:.2f}"


def _quote_one_mover(fetcher: Any, symbol: str, name: str) -> Dict[str, Any]:
    """Fetch one benchmark quote; never fabricate price on failure."""
    sym = symbol.upper().strip()
    row: Dict[str, Any] = {
        "symbol": sym,
        "name": name,
        "price": None,
        "change_pct": None,
        "day_low": None,
        "day_high": None,
        "day_range": None,
        "freshness": "missing",
        "source": None,
    }

    meta = fetcher.get_data_with_meta(sym, period="5d", interval="1d")
    df = meta.dataframe
    if df is not None and not df.empty and "Close" in df.columns:
        closes = [_safe_float(x) for x in df["Close"].tolist()]
        closes = [c for c in closes if c is not None]
        if closes:
            latest = closes[-1]
            row["price"] = round(latest, 4)
            row["source"] = meta.source or "yahoo"
            row["freshness"] = "ok" if meta.source != "empty" else "missing"
            if len(closes) >= 2 and closes[-2]:
                row["change_pct"] = round((latest / closes[-2] - 1.0) * 100.0, 2)
            last_bar = df.iloc[-1]
            low = _safe_float(last_bar.get("Low"))
            high = _safe_float(last_bar.get("High"))
            if low is not None and high is not None:
                row["day_low"] = round(low, 4)
                row["day_high"] = round(high, 4)
                row["day_range"] = f"{_format_price(sym, low)}–{_format_price(sym, high)}"

    if row["price"] is None:
        quote = fetcher.get_live_quote(sym)
        live = _safe_float(quote.get("price"))
        if live is not None:
            row["price"] = round(live, 4)
            row["source"] = quote.get("source") or "yahoo_live"
            row["freshness"] = "stale"
        else:
            row["freshness"] = "missing"
            row["source"] = meta.source or "empty"

    if row["price"] is not None:
        row["price_display"] = _format_price(sym, row["price"])
    else:
        row["price_display"] = None

    return row


def fetch_market_movers(*, force_refresh: bool = False) -> Dict[str, Any]:
    """
    Batch-fetch benchmark quotes from Yahoo with in-memory cache (10 min).

    Returns symbol, name, price, change_pct, day_range, freshness, source.
    """
    global _cache_payload, _cache_time

    now = time.time()
    if not force_refresh and _cache_payload and (now - _cache_time) < CACHE_TTL_SECONDS:
        return _cache_payload

    from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

    fetcher = YahooDataFetcher(cache_ttl=CACHE_TTL_SECONDS)
    movers: List[Dict[str, Any]] = []
    for symbol, name in MARKET_MOVERS.items():
        movers.append(_quote_one_mover(fetcher, symbol, name))
        time.sleep(0.25)

    ok_count = sum(1 for m in movers if m.get("freshness") == "ok")
    stale_count = sum(1 for m in movers if m.get("freshness") == "stale")
    missing_count = sum(1 for m in movers if m.get("freshness") == "missing")

    if ok_count == len(movers):
        overall_freshness = "live"
    elif ok_count + stale_count > 0:
        overall_freshness = "partial"
    else:
        overall_freshness = "missing"

    context = build_market_context_summary(movers)
    payload = {
        "generated_at": _utc_now_iso(),
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "source": "yahoo_finance",
        "freshness": overall_freshness,
        "movers": movers,
        "context": context,
        "summary": context.get("summary"),
        "counts": {
            "ok": ok_count,
            "stale": stale_count,
            "missing": missing_count,
            "total": len(movers),
        },
        "supervisor_link": "/research/supervisor",
        "next_command": "python main.py market-movers",
    }

    _cache_payload = payload
    _cache_time = now
    return payload


def cached_market_movers() -> Dict[str, Any]:
    """Read daily snapshots for page loads without starting provider requests."""
    from src.app.trading_workspace import market_board

    board = market_board()
    movers = [{"symbol": r["ticker"], "name": r["ticker"], "price": r["price"],
               "change_pct": r["change_pct"], "freshness": r["status"],
               "source": "saved daily cache", "as_of": r["as_of"], "day_range": None}
              for r in board["rows"] if r["ticker"] in {"QQQ", "SPY", "IWM"}]
    return {"movers": movers, "freshness": "cached_daily", "source": "saved daily cache",
            "summary": "Saved daily benchmark snapshots. See each symbol's date; this is not a live quote feed.",
            "context": {}, "next_command": "python main.py market-movers"}


def build_market_context_summary(movers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Rules-only 1–2 sentence macro read for research context.

    Covers risk tone, semis vs broad, and BTC risk appetite — never buy/sell advice.
    """
    spy = _mover_by_symbol(movers, "SPY")
    qqq = _mover_by_symbol(movers, "QQQ")
    smh = _mover_by_symbol(movers, "SMH")
    vix = _mover_by_symbol(movers, "^VIX")
    btc = _mover_by_symbol(movers, "BTC-USD")

    spy_chg = _safe_float((spy or {}).get("change_pct"))
    qqq_chg = _safe_float((qqq or {}).get("change_pct"))
    smh_chg = _safe_float((smh or {}).get("change_pct"))
    vix_level = _safe_float((vix or {}).get("price"))
    btc_chg = _safe_float((btc or {}).get("change_pct"))

    risk_tone = "mixed"
    if spy_chg is not None and qqq_chg is not None:
        if spy_chg >= 0.15 and qqq_chg >= 0.15 and (vix_level is None or vix_level < 22):
            risk_tone = "risk_on"
        elif spy_chg <= -0.15 and qqq_chg <= -0.15:
            risk_tone = "risk_off"
        elif spy_chg <= -0.35 or qqq_chg <= -0.35 or (vix_level is not None and vix_level >= 25):
            risk_tone = "risk_off"
        elif spy_chg >= 0.05 and qqq_chg >= 0.05:
            risk_tone = "risk_on"

    semis_vs_broad = "insufficient_data"
    if smh_chg is not None and spy_chg is not None:
        spread = smh_chg - spy_chg
        if spread >= 0.35:
            semis_vs_broad = "semis_leading"
        elif spread <= -0.35:
            semis_vs_broad = "semis_lagging"
        else:
            semis_vs_broad = "inline_with_broad"

    btc_appetite = "insufficient_data"
    if btc_chg is not None:
        if btc_chg >= 1.0:
            btc_appetite = "risk_seeking"
        elif btc_chg <= -1.0:
            btc_appetite = "risk_averse"
        else:
            btc_appetite = "neutral"

    parts: List[str] = []
    if risk_tone == "risk_on":
        parts.append("Broad benchmarks lean risk-on with SPY and QQQ both firm on the session.")
    elif risk_tone == "risk_off":
        parts.append("Broad benchmarks lean risk-off with equity indices under pressure.")
    else:
        parts.append("Broad market tone is mixed — SPY/QQQ are not aligned enough for a clear risk read.")

    if semis_vs_broad == "semis_leading":
        parts.append("Semiconductors (SMH) are outperforming the S&P, which supports growth/AI beta context.")
    elif semis_vs_broad == "semis_lagging":
        parts.append("Semiconductors (SMH) are lagging the S&P, which may temper high-beta single-name setups.")
    elif semis_vs_broad == "inline_with_broad":
        parts.append("Semis are tracking in line with the broad market.")

    if btc_appetite == "risk_seeking":
        parts.append("Bitcoin is up on the session, consistent with elevated risk appetite.")
    elif btc_appetite == "risk_averse":
        parts.append("Bitcoin is softer, consistent with cautious cross-asset risk appetite.")
    elif btc_appetite == "neutral" and btc_chg is not None:
        parts.append("Bitcoin is little changed versus the prior close.")

    summary = " ".join(parts[:2])
    if vix_level is not None and vix_level >= 25:
        summary += f" VIX at {vix_level:.1f} signals elevated volatility — research sizing should stay conservative."

    summary = summary.strip()
    for pat in _FORBIDDEN_SUMMARY_PATTERNS:
        if pat.search(summary):
            summary = "Macro context is available for research framing only — no directional trade guidance."

    return {
        "risk_tone": risk_tone,
        "semis_vs_broad": semis_vs_broad,
        "btc_appetite": btc_appetite,
        "summary": summary,
        "research_only": True,
    }


def fetch_market_movers_compact() -> Dict[str, Any]:
    """Compact payload for ticker overview chip (SPY, QQQ, BTC + summary)."""
    full = fetch_market_movers()
    focus_symbols = ("SPY", "QQQ", "BTC-USD")
    chips = [m for m in full.get("movers") or [] if str(m.get("symbol")) in focus_symbols]
    return {
        "generated_at": full.get("generated_at"),
        "freshness": full.get("freshness"),
        "summary": (full.get("context") or {}).get("summary") or full.get("summary"),
        "movers": chips,
        "context": full.get("context") or {},
        "supervisor_link": full.get("supervisor_link"),
    }


def clear_market_movers_cache() -> None:
    """Test helper — reset in-memory cache."""
    global _cache_payload, _cache_time
    _cache_payload = None
    _cache_time = 0.0
