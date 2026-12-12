"""TERMINAL-3 — options chain provider interface (no fabrication)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[2]

ProviderStatus = str  # OK | MISSING_API_KEY | AUTH_FAILED | RATE_LIMITED | NOT_AVAILABLE | STALE | FIXTURE_ONLY | FALLBACK_UNAVAILABLE


def load_options_config() -> Dict[str, Any]:
    path = ROOT / "configs" / "options_research.yaml"
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def fetch_options_chain(
    ticker: str,
    *,
    min_dte: int = 60,
    max_dte: int = 180,
    fixture: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Fetch normalized options chain or return explicit unavailable state."""
    sym = ticker.upper().strip()
    if fixture is not None:
        return _wrap_chain(sym, fixture, status="FIXTURE_ONLY", source="fixture")

    cfg = load_options_config()
    prefer = str((cfg.get("provider") or {}).get("prefer") or "yfinance")

    if prefer == "yfinance":
        result = _fetch_yfinance(sym, min_dte=min_dte, max_dte=max_dte)
        if result.get("contracts"):
            return result

    if os.getenv("POLYGON_API_KEY", "").strip():
        poly = _fetch_polygon_stub(sym)
        if poly.get("contracts"):
            return poly

    if result.get("provider_status") == "NOT_AVAILABLE":
        return result
    return {
        "ticker": sym,
        "provider_status": "FALLBACK_UNAVAILABLE",
        "message": "Options chain data is not loaded for this ticker.",
        "contracts": [],
        "underlying_price": None,
        "source": "none",
        "source_timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
        "config_hint": "Options data uses yfinance when available; no API key required.",
    }


def _wrap_chain(
    ticker: str,
    contracts: List[Dict[str, Any]],
    *,
    status: ProviderStatus,
    source: str,
    underlying_price: Optional[float] = None,
) -> Dict[str, Any]:
    return {
        "ticker": ticker,
        "provider_status": status,
        "contracts": contracts,
        "underlying_price": underlying_price,
        "contract_count": len(contracts),
        "source": source,
        "source_timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "research_only": True,
    }


def _fetch_yfinance(ticker: str, *, min_dte: int, max_dte: int) -> Dict[str, Any]:
    try:
        import yfinance as yf
    except ImportError:
        return {"ticker": ticker, "provider_status": "NOT_AVAILABLE", "contracts": [], "message": "yfinance not installed"}

    try:
        t = yf.Ticker(ticker)
        exps = list(getattr(t, "options", None) or [])
        if not exps:
            return {
                "ticker": ticker,
                "provider_status": "NOT_AVAILABLE",
                "contracts": [],
                "message": "No options expirations returned — chain may be unavailable for this symbol.",
                "research_only": True,
            }
        info = t.fast_info if hasattr(t, "fast_info") else {}
        underlying = float(getattr(info, "last_price", None) or getattr(info, "previous_close", None) or 0) or None
        if underlying is None:
            try:
                hist = t.history(period="5d")
                if not hist.empty:
                    underlying = float(hist["Close"].iloc[-1])
            except Exception:
                pass

        contracts: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        for exp_str in exps:
            exp_dt = datetime.strptime(exp_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            dte = (exp_dt - now).days
            if dte < min_dte or dte > max_dte:
                continue  # filter before downloading: one request per expiry kept, not per expiry listed
            try:
                chain = t.option_chain(exp_str)
            except Exception:
                continue
            for side, df in (("call", chain.calls), ("put", chain.puts)):
                if df is None or df.empty:
                    continue
                for _, row in df.iterrows():
                    contracts.append(_normalize_yf_row(ticker, underlying, exp_str, dte, side, row))

        if not contracts:
            return {
                "ticker": ticker,
                "provider_status": "NOT_AVAILABLE",
                "contracts": [],
                "underlying_price": underlying,
                "message": f"No contracts in DTE range {min_dte}-{max_dte}.",
                "research_only": True,
            }
        return _wrap_chain(ticker, contracts, status="OK", source="yfinance", underlying_price=underlying)
    except Exception as exc:
        return {
            "ticker": ticker,
            "provider_status": "NOT_AVAILABLE",
            "contracts": [],
            "message": str(exc)[:200],
            "research_only": True,
        }


def _normalize_yf_row(ticker: str, underlying: Optional[float], exp: str, dte: int, side: str, row) -> Dict[str, Any]:
    bid = _f(row.get("bid"))
    ask = _f(row.get("ask"))
    last = _f(row.get("lastPrice"))
    mid = None
    if bid is not None and ask is not None and bid > 0 and ask > 0:
        mid = round((bid + ask) / 2, 4)
    elif last is not None:
        mid = last

    def _g(name):
        v = row.get(name)
        return _f(v) if v is not None and str(v) != "nan" else None

    now = datetime.now(timezone.utc).replace(microsecond=0)
    ts = now.isoformat()
    quality = quote_quality(bid, ask, mid_from_last=mid is not None and not (bid and ask and bid > 0 and ask > 0), now=now)
    return {
        "ticker": ticker.upper(),
        "underlying_price": underlying,
        "contract_symbol": str(row.get("contractSymbol") or ""),
        "option_type": side,
        "expiration": exp,
        "days_to_expiration": dte,
        "strike": _f(row.get("strike")),
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "last": last,
        "volume": _i(row.get("volume")),
        "open_interest": _i(row.get("openInterest")),
        "implied_volatility": _g("impliedVolatility"),
        "delta": _g("delta") or "missing",
        "gamma": _g("gamma") or "missing",
        "theta": _g("theta") or "missing",
        "vega": _g("vega") or "missing",
        "source": "yfinance",
        "source_timestamp": ts,  # fetch time, kept for compatibility; Yahoo gives no bid/ask time
        "fetched_at": ts,
        "quote_time": None,  # market-data observation time of the bid/ask: Yahoo does not provide one
        "feed_delay_seconds": None,  # unknown for Yahoo option quotes
        "observation_time_basis": "none: fetched_at is the API fetch time, not when the bid/ask was observed",
        "last_trade_time": _iso(row.get("lastTradeDate")),
        "market_session": quality["market_session"],
        "quote_flags": quality["flags"],
        "freshness_status": quality["freshness_status"],
        # Two-sided and unflagged is all this can say; it is never 'verified' or 'live' without an observation time.
        "data_quality": "two_sided_untimed" if mid is not None and not quality["flags"] else "partial",
        "research_only": True,
    }


def us_options_session_open(now: Optional[datetime] = None) -> bool:
    """Regular US listed-options hours, 09:30-16:15 ET on weekdays. Exchange holidays are not modelled."""
    from zoneinfo import ZoneInfo
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    return et.weekday() < 5 and (9 * 60 + 30) <= et.hour * 60 + et.minute < (16 * 60 + 15)


def quote_quality(bid: Optional[float], ask: Optional[float], *, mid_from_last: bool = False,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """Label a quote honestly: a fetch time is not a quote time.

    - current: two-sided, uncrossed quote fetched while the session is open (still 15-minute-delayed at most providers);
    - closing_snapshot: the same, fetched while the market is closed; it must be re-quoted before any entry;
    - stale: no usable two-sided quote (missing, zero, crossed, or a last-trade price standing in for a mid).
    """
    flags: List[str] = []
    if bid is None or ask is None or bid <= 0 or ask <= 0:
        flags.append("no_two_sided_quote")
    elif bid > ask:
        flags.append("crossed")
    elif bid == ask:
        flags.append("locked")
    if mid_from_last:
        flags.append("mid_from_last_trade")
    session = "open" if us_options_session_open(now) else "closed"
    usable = not ({"no_two_sided_quote", "crossed", "mid_from_last_trade"} & set(flags))
    freshness = ("current" if session == "open" else "closing_snapshot") if usable else "stale"
    return {"flags": flags, "market_session": session, "freshness_status": freshness}


def _iso(value: Any) -> Optional[str]:
    try:
        if value is None or str(value) in ("nan", "NaT", ""):
            return None
        stamp = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
        if isinstance(stamp, datetime):
            return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).replace(microsecond=0).isoformat()
        return str(value)
    except Exception:
        return None


def _fetch_polygon_stub(ticker: str) -> Dict[str, Any]:
    """Polygon options require paid tier — return unavailable unless extended later."""
    key = os.getenv("POLYGON_API_KEY", "").strip()
    if not key:
        return {"ticker": ticker, "provider_status": "MISSING_API_KEY", "contracts": []}
    return {"ticker": ticker, "provider_status": "NOT_AVAILABLE", "contracts": [], "message": "Polygon options chain not configured"}


def _f(v) -> Optional[float]:
    if v is None:
        return None
    try:
        x = float(v)
        if x != x:
            return None
        return round(x, 6)
    except (TypeError, ValueError):
        return None


def _i(v) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
