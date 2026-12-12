"""Arca Desk v1.2 live fetch (configs/arca_desk_fetch_v1_1.json): fills the v1 input files from $0 sources.

Sleeve A decision support only. Nothing here registers a trial, places an order or touches research data:
- every file is written under data/desk/live_cache/<date>/ through guard_path(), which refuses any path outside that
  folder and anything under data/historical or src/data_acquisition/protected.py;
- the desk math stays in src/desk/five_agent.py (offline); this module only fetches and reshapes;
- keys come from .env by name and are never printed, stored, logged or put in an error message (errors carry only the
  source name, the HTTP status and the vendor's status word).

Sources (each verified 2026-12-11; see the config for what is not available at $0):
  Massive Stocks Basic  daily bars (end of day)
  Yahoo Finance chart   v1.2: today's 09:30-09:35 bar and the same bar over the prior sessions (same-source RVOL),
                        and the 13-week T-bill yield (^IRX) used as the option-model rate. Public JSON, no key, unofficial
  Yahoo Finance options v1.2: call bid/ask/OI (quotes may be delayed); IV and delta are solved here from the mid
  Finnhub free          quote (open/high/low/last/prior close), company news, earnings calendar with actual vs estimate
  Alpha Vantage free    v1.2: EPS estimate revision history (25 requests a day: swing passing names only)
  SEC EDGAR             8-Ks through src/desk/sec_events.py
  static calendar       FOMC / CPI / NFP from configs/desk_macro_calendar_v1.json
The owner can still override any field (--chain, --set); an override always wins over a fetched value.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from src.desk import five_agent as A

ROOT = Path(__file__).resolve().parents[2]
FETCH_CONFIG = ROOT / "configs/arca_desk_fetch_v1_1.json"
MACRO_CONFIG = ROOT / "configs/desk_macro_calendar_v1.json"
ET = ZoneInfo("America/New_York")
MASSIVE = "https://api.massive.com"
FINNHUB = "https://finnhub.io/api/v1"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{t}"
YAHOO_OPTIONS = "https://query1.finance.yahoo.com/v7/finance/options/{t}"
ALPHAVANTAGE = "https://www.alphavantage.co/query"
ALWAYS_FORBIDDEN = ("data/historical", "src/data_acquisition/protected.py")   # refused even if a config omits them
KEY_NAMES = {"massive": ("MASSIVE_API_KEY", "POLYGON_API_KEY"), "finnhub": ("FINNHUB_API_KEY",),
             "alphavantage": ("ALPHA_VANTAGE_API_KEY",)}
# Standing limits of the $0 sources (v1.2). Missing data found in a run is listed separately by missing_fields().
CAVEATS = ["option quotes: Yahoo Finance's public options endpoint (unofficial, no key; quotes may be delayed up to 15 minutes); "
           "delta and IV are Black-Scholes values solved from the bid/ask mid with r = ^IRX and no dividend, not vendor greeks",
           "09:30-09:35 bar and RVOL: Yahoo Finance 5-minute chart, numerator and denominator from the same source (vendors' 09:30 "
           "volumes differ materially, so the sources are never mixed)",
           "estimate revisions: Alpha Vantage EARNINGS_ESTIMATES free tier (25 requests a day), swing passing names only",
           "catalyst grades and critic notes are baseline rules (src/desk/baseline_agents.py) until a desk subagent or the owner "
           "overwrites them",
           "macro: static FOMC/CPI/NFP list (Finnhub economic calendar is premium); other prints are not listed"]
GAPS = CAVEATS   # v1.1 name, kept for callers

Http = Callable[[str, Dict[str, Any]], Tuple[int, Any]]


class CacheViolation(RuntimeError):
    """A write or read was aimed outside data/desk/live_cache or at a forbidden path."""


class SourceError(RuntimeError):
    """A source refused or failed. The message never contains the request (it may carry a key)."""


def load(path: Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def guard_path(path: Path, root: Path, forbidden: Iterable[str] = ()) -> Path:
    """The resolved path, if it lies inside the live cache root and inside no forbidden path; otherwise CacheViolation."""
    p, r = Path(path).resolve(), Path(root).resolve()
    if not p.is_relative_to(r):
        raise CacheViolation(f"refused: {p} is outside the desk live cache {r}")
    for f in dict.fromkeys((*ALWAYS_FORBIDDEN, *forbidden)):
        fp = (ROOT / f).resolve()
        if p == fp or p.is_relative_to(fp) or r.is_relative_to(fp):
            raise CacheViolation(f"refused: {p} touches forbidden path {f}")
    return p


class _Keys(dict):
    def __repr__(self) -> str:          # never show values, even by accident
        return f"<keys {sorted(self)} masked>"

    __str__ = __repr__


def read_keys(env_file: Path = ROOT / ".env") -> _Keys:
    from dotenv import dotenv_values
    env = dotenv_values(env_file)
    out = _Keys()
    for source, names in KEY_NAMES.items():
        for n in names:
            v = (env.get(n) or "").strip()
            if v:
                out[source] = v
                break
    return out


def _http_get(url: str, params: Dict[str, Any]) -> Tuple[int, Any]:
    import requests
    try:
        r = requests.get(url, params=params, timeout=30)
    except Exception as exc:            # never echo the request
        raise SourceError(f"network error {type(exc).__name__}") from None
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, None


class YahooHttp:
    """Yahoo Finance's public JSON endpoints (no key, unofficial). The options endpoint needs a session cookie and a
    crumb, fetched once per run. Errors carry only the status, never the request."""
    HEADERS = {"User-Agent": "Mozilla/5.0"}   # no 'Accept: application/json': getcrumb answers 406 to it (seen live 2026-12-11)

    def __init__(self) -> None:
        self._s: Any = None
        self._crumb: Optional[str] = None

    def __call__(self, url: str, params: Dict[str, Any]) -> Tuple[int, Any]:
        import requests
        try:
            if self._s is None:
                self._s = requests.Session()
                self._s.headers.update(self.HEADERS)
            if "/v7/finance/options/" in url:
                if self._crumb is None:
                    self._s.get("https://fc.yahoo.com/", timeout=15)          # sets the session cookie (answers 404)
                    r = self._s.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=15)
                    self._crumb = r.text.strip() if r.status_code == 200 else ""
                params = {**params, "crumb": self._crumb}
            r = self._s.get(url, params=params, timeout=30)
        except Exception as exc:
            raise SourceError(f"yahoo network error {type(exc).__name__}") from None
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None


# ---------------------------------------------------------------- Black-Scholes (option leg: IV and delta from the mid)
def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_call(spot: float, strike: float, t: float, r: float, vol: float) -> float:
    d1 = (math.log(spot / strike) + (r + vol * vol / 2) * t) / (vol * math.sqrt(t))
    return spot * _ncdf(d1) - strike * math.exp(-r * t) * _ncdf(d1 - vol * math.sqrt(t))


def bs_call_delta(spot: float, strike: float, t: float, r: float, vol: float) -> float:
    return _ncdf((math.log(spot / strike) + (r + vol * vol / 2) * t) / (vol * math.sqrt(t)))


def implied_vol(price: float, spot: float, strike: float, t: float, r: float, lo: float = 1e-3, hi: float = 5.0) -> Optional[float]:
    """European call IV by bisection; None when the price is outside the no-arbitrage band (then no delta is claimed)."""
    if not (t > 0 and spot > 0 and strike > 0) or price <= max(0.0, spot - strike * math.exp(-r * t)) or price >= spot:
        return None
    if not bs_call(spot, strike, t, r, lo) <= price <= bs_call(spot, strike, t, r, hi):
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if bs_call(spot, strike, t, r, mid) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def _hhmm(text: str) -> Tuple[int, int]:
    h, m = (int(x) for x in text.split(":"))
    return h, m


def session_date(ms: float) -> date:
    """Session date of a Massive DAILY bar. Massive stamps it at 00:00 UTC of the session (seen 2026-12-11: converting to
    ET put every bar on the previous evening); some feeds use 00:00 ET. Noon-shifted UTC is right for both."""
    return (datetime.fromtimestamp(ms / 1000, timezone.utc) + timedelta(hours=12)).date()


def last_finished_session(now: datetime, ready_et_hour: int = 17) -> date:
    """The newest weekday session whose end-of-day bar should exist by `now` (holidays not modelled: a holiday only
    costs one extra request per run)."""
    t = now.astimezone(ET)
    d = t.date() if t.hour >= ready_et_hour else t.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def hv20(closes: List[float], n: int = 20) -> Optional[float]:
    """Annualised close-to-close volatility of the last n returns, as a decimal (0.45 = 45%); compare with IV as a decimal."""
    if len(closes) < n + 1:
        return None
    r = [math.log(b / a) for a, b in zip(closes[-n - 1:-1], closes[-n:]) if a > 0 and b > 0]
    if len(r) < n:
        return None
    m = sum(r) / n
    return round(math.sqrt(sum((x - m) ** 2 for x in r) / (n - 1)) * math.sqrt(252), 4)


class LiveFetcher:
    """One desk run's sources and cache. Daily and historical bars are cached per date; quotes are always refreshed."""

    def __init__(self, day: date, *, root: Optional[Path] = None, cfg: Optional[Dict[str, Any]] = None,
                 http: Optional[Http] = None, sec_http: Optional[Callable[[str, str], Any]] = None,
                 sec_ua: Optional[str] = None, keys: Optional[Dict[str, str]] = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, refresh: bool = False, now: Optional[datetime] = None,
                 yahoo: Optional[Http] = None):
        self.cfg = cfg or load(FETCH_CONFIG)
        self.forbidden = self.cfg["forbidden_paths"]
        self.root = Path(root) if root else ROOT / self.cfg["live_cache"]
        self.day = day
        self.dir = guard_path(self.root / day.isoformat(), self.root, self.forbidden)
        self.http = http or _http_get
        self.yahoo = yahoo or YahooHttp()
        self.sec_http, self.sec_ua = sec_http, sec_ua
        self._keys = _Keys(keys) if keys is not None else None
        self.sleep, self.clock, self.refresh = sleep, clock, refresh
        self.now = now or datetime.now(timezone.utc)
        self._last_massive: Optional[float] = None
        self.log: List[Dict[str, Any]] = []

    # ------------------------------------------------------------ cache
    @property
    def keys(self) -> _Keys:
        if self._keys is None:
            self._keys = read_keys()
        return self._keys

    def path(self, rel: str) -> Path:
        return guard_path(self.dir / rel, self.root, self.forbidden)

    def write(self, rel: str, obj: Any) -> Path:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".partial")
        tmp.write_text(json.dumps(obj, indent=1, default=str))
        tmp.replace(p)
        return p

    def read(self, rel: str) -> Any:
        p = self.path(rel)
        return json.loads(p.read_text()) if p.exists() else None

    def _cached(self, rel: str, source: str, what: str, fn: Callable[[], Any], *, always: bool = False) -> Any:
        if not (always or self.refresh):
            hit = self.read(rel)
            if hit is not None:
                self.log.append({"source": source, "what": what, "result": "cache"})
                return hit["data"]
        try:
            data = fn()
        except SourceError as exc:
            self.log.append({"source": source, "what": what, "result": f"error: {exc}"})
            return None
        self.write(rel, {"source": source, "what": what, "fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         "storage": self.cfg["storage"], "data": data})
        self.log.append({"source": source, "what": what, "result": "fetched"})
        return data

    # ------------------------------------------------------------ Massive (paced, end of day)
    def _massive(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if "massive" not in self.keys:
            raise SourceError("massive: no MASSIVE_API_KEY in .env")
        pace = float(self.cfg["sources"]["massive_pace_seconds"])
        for attempt in range(3):
            if self._last_massive is not None:
                wait = pace - (self.clock() - self._last_massive)
                if wait > 0:
                    self.sleep(wait)
            status, j = self.http(url, {**params, "apiKey": self.keys["massive"]})
            self._last_massive = self.clock()
            if status == 429 and attempt < 2:
                self.sleep(65)
                continue
            vendor = (j or {}).get("status") if isinstance(j, dict) else None
            if status != 200 or vendor not in ("OK", "DELAYED"):
                raise SourceError(f"massive HTTP {status} {vendor}")
            return j
        raise SourceError("massive HTTP 429 rate limit")

    def daily_bars(self, ticker: str) -> Optional[Dict[str, Any]]:
        t = ticker.upper()
        lb = self.cfg["sources"]["daily_bars"]["lookback_calendar_days"]

        def go():
            j = self._massive(f"{MASSIVE}/v2/aggs/ticker/{t}/range/1/day/{self.day - timedelta(days=lb)}/{self.day}",
                              {"adjusted": "true", "sort": "asc", "limit": 50000})
            bars = [{"date": session_date(r["t"]).isoformat(), "o": r["o"], "h": r["h"], "l": r["l"], "c": r["c"], "v": r.get("v")}
                    for r in j.get("results") or [] if session_date(r["t"]) <= self.day]
            return {"vendor_status": j.get("status"), "bars": bars}
        rel = f"raw/massive_daily_{t}.json"
        hit = None if self.refresh else self.read(rel)
        stale = bool(hit and hit["data"]["bars"] and hit["data"]["bars"][-1]["date"] < last_finished_session(self.now).isoformat()
                     and hit["fetched_utc"] < self.now.astimezone(timezone.utc).isoformat(timespec="seconds")[:13])
        return self._cached(rel, "massive", f"daily bars {t}", go, always=stale)

    def first5_avg_volume(self, ticker: str) -> Optional[Dict[str, Any]]:
        """Mean volume of the 09:30-09:35 bar over the last N sessions before today (the RVOL denominator)."""
        t = ticker.upper()
        s = self.cfg["sources"]["first5_volume"]

        def go():
            j = self._massive(f"{MASSIVE}/v2/aggs/ticker/{t}/range/5/minute/{self.day - timedelta(days=s['lookback_calendar_days'])}/"
                              f"{self.day - timedelta(days=1)}", {"adjusted": "true", "sort": "asc", "limit": 50000})
            per = {}
            for r in j.get("results") or []:
                ts = datetime.fromtimestamp(r["t"] / 1000, timezone.utc).astimezone(ET)
                if ts.hour == 9 and ts.minute == 30 and ts.date() < self.day:
                    per[ts.date().isoformat()] = r.get("v")
            days = sorted(per)[-s["sessions"]:]
            vols = [per[d] for d in days if per[d]]
            return {"sessions": days, "n": len(vols), "avg_vol_5m": round(sum(vols) / len(vols), 1) if vols else None}
        return self._cached(f"raw/massive_first5_{t}.json", "massive", f"09:30 5-minute volume {t}", go)

    # ------------------------------------------------------------ Finnhub (free tier)
    def _finnhub(self, endpoint: str, params: Dict[str, Any]) -> Any:
        if "finnhub" not in self.keys:
            raise SourceError("finnhub: no FINNHUB_API_KEY in .env")
        status, j = self.http(f"{FINNHUB}/{endpoint}", {**params, "token": self.keys["finnhub"]})
        if status != 200 or j is None or (isinstance(j, dict) and j.get("error")):
            raise SourceError(f"finnhub {endpoint} HTTP {status}")
        return j

    def quote(self, ticker: str) -> Optional[Dict[str, Any]]:
        t = ticker.upper()

        def go():
            q = self._finnhub("quote", {"symbol": t})
            if not q.get("t"):
                raise SourceError(f"finnhub quote {t}: empty")
            return {"open": q.get("o") or None, "high": q.get("h") or None, "low": q.get("l") or None, "last": q.get("c"),
                    "prev_close": q.get("pc"), "quote_time": datetime.fromtimestamp(q["t"], timezone.utc).astimezone(ET)
                    .isoformat(timespec="seconds")}
        return self._cached(f"raw/finnhub_quote_{t}.json", "finnhub", f"quote {t}", go, always=True)

    def news(self, ticker: str, days: int) -> Optional[List[Dict[str, Any]]]:
        """Newest first, up to max_scan_headlines (v1.2: the baseline grader scans all of them since the prior close;
        the subagents' candidates file still shows max_headlines)."""
        t = ticker.upper()
        nc = self.cfg["sources"]["news"]
        n = nc.get("max_scan_headlines", nc["max_headlines"])

        def go():
            rows = self._finnhub("company-news", {"symbol": t, "from": (self.day - timedelta(days=days)).isoformat(),
                                                  "to": self.day.isoformat()})
            rows = sorted((r for r in rows if r.get("headline")), key=lambda r: r.get("datetime", 0), reverse=True)[:n]
            return [{"time_et": datetime.fromtimestamp(r["datetime"], timezone.utc).astimezone(ET).isoformat(timespec="minutes"),
                     "headline": r["headline"], "source": r.get("source"), "summary": (r.get("summary") or "")[:280],
                     "url": r.get("url")} for r in rows]
        return self._cached(f"raw/finnhub_news_{t}.json", "finnhub", f"news {t}", go, always=True)

    def next_earnings(self, ticker: str) -> Optional[Dict[str, Any]]:
        t = ticker.upper()
        h = self.cfg["sources"]["earnings"]["horizon_days"]

        def go():
            j = self._finnhub("calendar/earnings", {"symbol": t, "from": self.day.isoformat(),
                                                    "to": (self.day + timedelta(days=h)).isoformat()})
            rows = sorted((r for r in j.get("earningsCalendar") or [] if str(r.get("symbol", "")).upper() == t and r.get("date")),
                          key=lambda r: r["date"])
            r = next((r for r in rows if r["date"][:10] >= self.day.isoformat()), None)
            return {"date": r["date"][:10], "hour": r.get("hour") or None} if r else {"date": None}
        return self._cached(f"raw/finnhub_earnings_{t}.json", "finnhub", f"earnings {t}", go)

    def recent_earnings(self, ticker: str) -> Optional[List[Dict[str, Any]]]:
        """v1.2: reports dated the previous weekday or today, with Finnhub's actual vs estimate (the day catalyst)."""
        from src.desk.sec_events import previous_weekday
        t = ticker.upper()

        def go():
            j = self._finnhub("calendar/earnings", {"symbol": t, "from": previous_weekday(self.day).isoformat(),
                                                    "to": self.day.isoformat()})
            return [{"date": r["date"][:10], "hour": r.get("hour") or None, "eps_actual": r.get("epsActual"),
                     "eps_estimate": r.get("epsEstimate"), "revenue_actual": r.get("revenueActual"),
                     "revenue_estimate": r.get("revenueEstimate")}
                    for r in j.get("earningsCalendar") or [] if str(r.get("symbol", "")).upper() == t and r.get("date")]
        return self._cached(f"raw/finnhub_recent_earnings_{t}.json", "finnhub", f"recent earnings {t}", go, always=True)

    # ------------------------------------------------------------ Yahoo Finance (v1.2, public JSON, no key)
    def _yahoo_chart(self, symbol: str, params: Dict[str, Any]) -> Dict[str, Any]:
        status, j = self.yahoo(YAHOO_CHART.format(t=symbol.replace("^", "%5E")), params)
        ch = (j or {}).get("chart") if isinstance(j, dict) else None
        if status != 200 or not ch or ch.get("error") or not ch.get("result"):
            raise SourceError(f"yahoo chart {symbol} HTTP {status}")
        return ch["result"][0]

    def first_bar_final_at(self) -> datetime:
        h, m = _hhmm(self.cfg["sources"]["intraday_5m"]["first_bar_final_et"])
        return datetime(self.day.year, self.day.month, self.day.day, h, m, tzinfo=ET)

    def intraday_5m(self, ticker: str) -> Optional[Dict[str, Any]]:
        """Today's 09:30-09:35 bar (o, h, l, c, v) and that bar's mean volume over the prior N sessions, both from the
        Yahoo 5-minute chart, so RVOL never mixes sources. The bar counts only when fetched after first_bar_final_et;
        a cache without a final bar (a pre-market or 09:3x run) is refetched, never reused."""
        t = ticker.upper()
        s = self.cfg["sources"]["intraday_5m"]
        final = self.now.astimezone(ET) >= self.first_bar_final_at()

        def go():
            r = self._yahoo_chart(t, {"interval": "5m", "range": s["range"], "includePrePost": "false"})
            q = ((r.get("indicators") or {}).get("quote") or [{}])[0]
            per: Dict[str, float] = {}
            today = None
            for i, ts in enumerate(r.get("timestamp") or []):
                d = datetime.fromtimestamp(ts, timezone.utc).astimezone(ET)
                if not (d.hour == 9 and d.minute == 30):
                    continue
                bar = {k: (q.get(name) or [None] * (i + 1))[i] for k, name in
                       (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"), ("v", "volume"))}
                if any(v is None for v in bar.values()):
                    continue
                if d.date() == self.day:
                    today = {**bar, "bar_start_et": d.isoformat(timespec="minutes")}
                elif d.date() < self.day:
                    per[d.date().isoformat()] = bar["v"]
            days = sorted(per)[-s["sessions"]:]
            vols = [per[d] for d in days if per[d]]
            meta = r.get("meta") or {}
            mt = meta.get("regularMarketTime")
            return {"today_first5": today if (today and final) else None, "first_bar_final": bool(today and final),
                    "today_first5_unfinished": None if final else today, "sessions": days, "n": len(vols),
                    "avg_vol_5m": round(sum(vols) / len(vols), 1) if vols else None, "exchange": meta.get("exchangeName"),
                    "market_time_et": datetime.fromtimestamp(mt, timezone.utc).astimezone(ET).isoformat(timespec="seconds") if mt else None}
        rel = f"raw/yahoo_5m_{t}.json"
        hit = None if self.refresh else self.read(rel)
        done = bool(hit and (hit.get("data") or {}).get("first_bar_final"))
        return self._cached(rel, "yahoo", f"5-minute bars {t}", go, always=not done)

    def risk_free(self) -> Optional[Dict[str, Any]]:
        """13-week T-bill yield (^IRX, percent) as a decimal: the rate in the option model."""
        def go():
            meta = self._yahoo_chart("^IRX", {"interval": "1d", "range": "5d"}).get("meta") or {}
            px, mt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
            if not isinstance(px, (int, float)) or not 0 <= px < 25:
                raise SourceError("yahoo ^IRX: no usable yield")
            return {"rate": round(px / 100, 5), "symbol": "^IRX",
                    "market_time_et": datetime.fromtimestamp(mt, timezone.utc).astimezone(ET).isoformat(timespec="seconds") if mt else None}
        return self._cached("raw/yahoo_rate_IRX.json", "yahoo", "13-week T-bill yield", go)

    def _yahoo_options(self, t: str, expiry: Optional[int]) -> Dict[str, Any]:
        status, j = self.yahoo(YAHOO_OPTIONS.format(t=t), {"date": expiry} if expiry else {})
        oc = (j or {}).get("optionChain") if isinstance(j, dict) else None
        if status != 200 or not oc or oc.get("error") or not oc.get("result"):
            raise SourceError(f"yahoo options {t} HTTP {status}")
        return oc["result"][0]

    def option_chain(self, ticker: str, dte_min: int, dte_max: int) -> Optional[Dict[str, Any]]:
        """v1.2: in-the-money calls for the expiries with dte_min <= DTE <= dte_max, in pick_contract's format. Bid, ask,
        OI and spot come from Yahoo; IV is solved from the bid/ask mid and delta follows from it (r = ^IRX, no dividend).
        A quote without a positive bid and ask, or whose mid has no IV, is left out and counted, never given a delta."""
        t = ticker.upper()
        oc = self.cfg["sources"]["option_chain"]

        def go():
            base = self._yahoo_options(t, None)
            spot = (base.get("quote") or {}).get("regularMarketPrice")
            if not isinstance(spot, (int, float)) or spot <= 0:
                raise SourceError(f"yahoo options {t}: no spot")
            rate = (self.risk_free() or {}).get("rate")
            if rate is None:
                raise SourceError("yahoo ^IRX unavailable: no delta without a rate")
            exps = [e for e in base.get("expirationDates") or []
                    if dte_min <= (datetime.fromtimestamp(e, timezone.utc).date() - self.day).days <= dte_max][:oc["max_expiries"]]
            at = datetime.now(timezone.utc)
            quote_time = at.astimezone(ET).isoformat(timespec="seconds")
            calls, skipped = [], {"no_bid_ask": 0, "no_iv": 0, "outside_strike_band": 0}
            for e in exps:
                res = base if e == (base.get("options") or [{}])[0].get("expirationDate") else self._yahoo_options(t, e)
                exp_d = datetime.fromtimestamp(e, timezone.utc).date()
                exp_close = datetime(exp_d.year, exp_d.month, exp_d.day, 16, 0, tzinfo=ET)
                yrs = (exp_close - at).total_seconds() / (365.0 * 86400)
                for c in ((res.get("options") or [{}])[0]).get("calls") or []:
                    k, bid, ask = c.get("strike"), c.get("bid"), c.get("ask")
                    if not (isinstance(k, (int, float)) and spot * (1 - oc["max_itm_pct"] / 100) <= k < spot):
                        skipped["outside_strike_band"] += 1
                        continue
                    if not (isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and 0 < bid <= ask):
                        skipped["no_bid_ask"] += 1
                        continue
                    iv = implied_vol((bid + ask) / 2, spot, k, yrs, rate)
                    if iv is None:
                        skipped["no_iv"] += 1
                        continue
                    lt = c.get("lastTradeDate")
                    calls.append({"expiry": exp_d.isoformat(), "strike": k, "right": "C", "bid": bid, "ask": ask,
                                  "delta": round(bs_call_delta(spot, k, yrs, rate, iv), 3), "iv": round(iv, 4),
                                  "open_interest": int(c.get("openInterest") or 0), "volume": c.get("volume"),
                                  "quote_time": quote_time, "contract": c.get("contractSymbol"),
                                  "last_trade_et": datetime.fromtimestamp(lt, timezone.utc).astimezone(ET).isoformat(timespec="minutes") if lt else None,
                                  "iv_vendor": c.get("impliedVolatility"),
                                  "greeks_source": "Black-Scholes from the bid/ask mid, r = ^IRX, no dividend"})
            return {"spot": spot, "rate": rate, "expiries": [datetime.fromtimestamp(e, timezone.utc).date().isoformat() for e in exps],
                    "calls": calls, "skipped": skipped, "quote_time": quote_time, "quote_delay_note": oc["quote_delay_note"]}
        return self._cached(f"raw/yahoo_chain_{t}.json", "yahoo", f"option chain {t}", go, always=True)

    # ------------------------------------------------------------ Alpha Vantage (v1.2, free tier, 25 a day)
    def estimate_revisions(self, ticker: str) -> Optional[Dict[str, Any]]:
        """Direction of the next fiscal quarter's mean EPS estimate against 30 days ago: up, down, or flat inside
        +/- flat_band_pct. Cached for the day (the free tier allows 25 requests a day)."""
        t = ticker.upper()
        rv = self.cfg["sources"]["revisions"]

        def go():
            if "alphavantage" not in self.keys:
                raise SourceError("alphavantage: no ALPHA_VANTAGE_API_KEY in .env")
            status, j = self.http(ALPHAVANTAGE, {"function": "EARNINGS_ESTIMATES", "symbol": t, "apikey": self.keys["alphavantage"]})
            if status != 200 or not isinstance(j, dict) or not j.get("estimates"):
                raise SourceError(f"alphavantage EARNINGS_ESTIMATES {t} HTTP {status}" +
                                  (" (limit or plan message)" if isinstance(j, dict) and ({"Information", "Note"} & set(j)) else ""))
            rows = sorted((e for e in j["estimates"] if "quarter" in str(e.get("horizon", "")).lower()
                           and str(e.get("date", "")) >= self.day.isoformat()), key=lambda e: e["date"])
            e = rows[0] if rows else None
            try:
                now_, ago = float(e["eps_estimate_average"]), float(e["eps_estimate_average_30_days_ago"])
            except (TypeError, ValueError, KeyError):
                raise SourceError(f"alphavantage EARNINGS_ESTIMATES {t}: no quarter estimate with a 30-day history") from None
            chg = (now_ - ago) / abs(ago) * 100 if ago else None
            band = rv["flat_band_pct"]
            direction = ("up" if now_ > ago else "down" if now_ < ago else "flat") if chg is None else \
                        ("up" if chg > band else "down" if chg < -band else "flat")
            return {"direction": direction, "quarter_end": e["date"], "eps_estimate_now": now_, "eps_estimate_30d_ago": ago,
                    "change_pct": None if chg is None else round(chg, 2), "flat_band_pct": band,
                    "revisions_up_30d": e.get("eps_estimate_revision_up_trailing_30_days"),
                    "revisions_down_30d": e.get("eps_estimate_revision_down_trailing_30_days")}
        return self._cached(f"raw/alphavantage_estimates_{t}.json", "alphavantage", f"EPS estimate revisions {t}", go)

    # ------------------------------------------------------------ SEC EDGAR 8-Ks
    def filings(self, tickers: List[str]) -> Optional[Dict[str, Any]]:
        from src.desk import sec_events

        def go():
            res = sec_events.fetch(tickers, now=self.now, http=self.sec_http, ua=self.sec_ua, cache=self.path("raw/sec_company_tickers.json"))
            if res.get("status") in ("NOT_CONFIGURED", "ERROR"):
                raise SourceError(f"sec {res.get('status')}")
            return {k: res.get(k) for k in ("status", "window", "filings", "warnings", "errors")}
        return self._cached("raw/sec_8k.json", "sec_edgar", "8-K filings", go, always=True)


# ---------------------------------------------------------------- macro calendar
def macro_events(day: date, now: datetime, cal: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    cal = cal or load(MACRO_CONFIG)
    out = []
    for e in cal["events"]:
        if e["date"] != day.isoformat():
            continue
        rule = cal["rules"][e["kind"]]
        hh, mm = (int(x) for x in rule["time_et"].split(":"))
        at = datetime(day.year, day.month, day.day, hh, mm, tzinfo=ET)
        released = now >= at
        out.append({"name": e["kind"], "time_et": rule["time_et"], "released": released,
                    "blocking": bool(rule["blocks_day_trades"]) and not released, "note": e.get("note", rule["why"])})
    return out


# ---------------------------------------------------------------- input builders (the v1 schemas)
def _prior(bars: List[Dict[str, Any]], day: date) -> List[Dict[str, Any]]:
    return [b for b in bars if b["date"] < day.isoformat()]


def swing_universe(cy: Optional[Dict[str, Any]], wl: Dict[str, Any]) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    cy_rows = {r["ticker"]: r for r in (cy or {}).get("watchlist", [])}
    return list(dict.fromkeys(list(cy_rows) + wl["core_leaders"])), cy_rows


def build_swing_inputs(fx: LiveFetcher, universe: List[str], cy_rows: Dict[str, Dict[str, Any]], account: float,
                       chain_reads: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    spy = fx.daily_bars("SPY")
    spy_bars = (spy or {}).get("bars", [])
    tickers = {}
    for t in universe:
        d = fx.daily_bars(t)
        bars = (d or {}).get("bars", [])
        e = fx.next_earnings(t) or {}
        cy_next = ((cy_rows.get(t) or {}).get("earnings") or {}).get("expected_next")
        dates = [x for x in (e.get("date"), cy_next) if x]
        tickers[t] = {"bars": [{"h": b["h"], "l": b["l"], "c": b["c"]} for b in bars],
                      "last_bar_date": bars[-1]["date"] if bars else None, "vendor_status": (d or {}).get("vendor_status"),
                      "next_earnings": min(dates) if dates else None,
                      "next_earnings_sources": {"finnhub": e.get("date"), "finnhub_hour": e.get("hour"), "cyborg_sec_rule": cy_next},
                      "hv20": hv20([b["c"] for b in bars]), "revisions": "not fetched", "catalysts": "",
                      "chain": list((chain_reads or {}).get(t, [])),
                      "chain_source": "owner reads (--chain)" if (chain_reads or {}).get(t) else None}
    return {"date": fx.day.isoformat(), "account": {"equity": account}, "spy_closes": [b["c"] for b in spy_bars],
            "spy_last_bar_date": spy_bars[-1]["date"] if spy_bars else None, "tickers": tickers,
            "_source": "arca_desk --fetch v1.2 (Massive daily bars, Finnhub earnings, CYBORG expected dates; Yahoo calls and "
                       "Alpha Vantage revisions for trend-passing names; --chain owner reads win)"}


def add_swing_live_legs(fx: LiveFetcher, inp: Dict[str, Any], swing_cfg: Dict[str, Any]) -> List[str]:
    """v1.2: for each name whose trend filter passes, fetch its call quotes (unless the owner gave --chain) and its
    estimate revisions. Names that fail the filter cost no request. Returns the tickers it filled."""
    done = []
    for t, x in inp["tickers"].items():
        if A.trend_filter(x["bars"], inp.get("spy_closes") or None, swing_cfg)["status"] != "PASS":
            continue
        x["needs_chain"] = True
        if not x["chain"]:
            ch = fx.option_chain(t, swing_cfg["dte_min"], swing_cfg["dte_hard_max"])
            if ch:
                x["chain"], x["chain_source"] = ch["calls"], f"yahoo options {ch['quote_time']} ({ch['quote_delay_note']})"
                x["chain_meta"] = {k: ch[k] for k in ("spot", "rate", "expiries", "skipped", "quote_time")}
        rv = fx.estimate_revisions(t)
        if rv:
            x["revisions"], x["revisions_detail"] = rv["direction"], rv
        done.append(t)
    return done


DAY_REQUIRED = ("prev_close", "open", "atr14", "or5_high", "or5_close", "vol_5m", "avg_vol_5m_14d")


def build_day_inputs(fx: LiveFetcher, tickers: List[str], now: datetime, account: float,
                     catalysts: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """v1.2: after first_bar_final_et the 09:30-09:35 bar (open, high, close, volume) and the RVOL denominator come from
    the Yahoo 5-minute chart, one source for both. The open is that bar's open (the same print the or5 close is compared
    with); the Finnhub quote open is the fallback, and the source of each open is recorded."""
    opened = now.astimezone(ET).time() >= datetime(2000, 1, 1, 9, 30).time()
    min_n = fx.cfg["sources"]["intraday_5m"]["min_sessions"]
    market: Dict[str, Any] = {}
    for idx in ("SPY", "QQQ"):
        prior = _prior((fx.daily_bars(idx) or {}).get("bars", []), fx.day)
        q = fx.quote(idx) or {}
        bar = (fx.intraday_5m(idx) or {}).get("today_first5")
        qo = q.get("open") if opened else None
        market[idx] = {"prev_close": prior[-1]["c"] if prior else q.get("prev_close"),
                       "open": bar["o"] if bar else qo, "open_source": "yahoo 09:30 bar" if bar else ("finnhub quote" if qo else None),
                       "last": q.get("last"), "atr14": A.atr(prior, 14), "quote_time": q.get("quote_time")}
    market["macro"] = macro_events(fx.day, now)
    stocks = []
    for t in tickers:
        prior = _prior((fx.daily_bars(t) or {}).get("bars", []), fx.day)
        q = fx.quote(t) or {}
        y = fx.intraday_5m(t) or {}
        bar = y.get("today_first5")
        a14 = A.atr(prior, 14)
        pc = prior[-1]["c"] if prior else q.get("prev_close")
        qo = q.get("open") if opened else None
        levels = sorted({round(x, 2) for x in ([prior[-1]["h"]] if prior else []) +
                         [max(b["h"] for b in prior[-n:]) for n in (20, 252) if len(prior) >= n]})
        same_n = (y.get("n") or 0) >= min_n
        s = {"ticker": t.upper(), "prev_close": pc, "open": bar["o"] if bar else qo,
             "open_source": "yahoo 09:30 bar" if bar else ("finnhub quote" if qo else None), "last": q.get("last"),
             "quote_time": q.get("quote_time"), "atr14": a14,
             "or5_high": bar["h"] if bar else None, "or5_low": bar["l"] if bar else None, "or5_close": bar["c"] if bar else None,
             "vol_5m": bar["v"] if bar else None, "or5_source": f"yahoo 5m chart, bar {bar['bar_start_et']}" if bar else None,
             "avg_vol_5m_14d": y.get("avg_vol_5m") if same_n else None, "avg_vol_sessions": y.get("n"),
             "rvol_source": f"yahoo 09:30 bar / mean of {y.get('n')} prior sessions (same source)" if same_n else None,
             "resistance_levels": levels,
             "indicative_gap_atr": round((q["last"] - pc) / a14, 3) if (q.get("last") and pc and a14) else None,
             "catalyst": (catalysts or {}).get(t.upper())}
        stocks.append(s)
    return {"date": fx.day.isoformat(), "as_of_et": now.astimezone(ET).isoformat(timespec="minutes"),
            "first_bar_final_et": fx.cfg["sources"]["intraday_5m"]["first_bar_final_et"],
            "account": {"equity": account, "open_notional": 0}, "market": market, "stocks": stocks,
            "_source": "arca_desk --fetch v1.2 (Massive prior bars, Yahoo 5-minute chart for the 09:30-09:35 bar and RVOL, "
                       "Finnhub quotes, static macro calendar)"}


def missing_fields(mode: str, inp: Dict[str, Any]) -> List[str]:
    """What this run still lacks after every source was tried (the portal's 'Known gaps'). Empty when complete."""
    out = []
    if mode == "day":
        for k in ("SPY", "QQQ"):
            m = (inp.get("market") or {}).get(k) or {}
            miss = [f for f in ("prev_close", "open", "last") if m.get(f) is None]
            if miss:
                out.append(f"{k}: {', '.join(miss)} not available")
        for s in inp.get("stocks", []):
            miss = [f for f in DAY_REQUIRED if s.get(f) is None]
            if miss:
                out.append(f"{s['ticker']}: {', '.join(miss)} not available" +
                           (" (the 09:30-09:35 bar is final after " + str(inp.get("first_bar_final_et")) + " ET)"
                            if {"or5_high", "or5_close", "vol_5m"} & set(miss) else ""))
    else:
        for t, x in (inp.get("tickers") or {}).items():
            if x.get("needs_chain") and not x.get("chain"):
                out.append(f"{t}: trend filter passes but no option quotes were fetched")
            if x.get("needs_chain") and str(x.get("revisions", "")).startswith("not fetched"):
                out.append(f"{t}: estimate revisions not fetched")
    return out


def company_names(fx: LiveFetcher, tickers: List[str]) -> Dict[str, List[str]]:
    """Lower-case names a headline must contain (with the ticker) to count for that company: the first word of SEC's
    registrant title (from the cached ticker map) plus configs' name_aliases."""
    raw = fx.read("raw/sec_company_tickers.json") or {}
    titles = {str(v.get("ticker", "")).upper(): str(v.get("title", "")) for v in raw.values() if isinstance(v, dict)}
    alias = fx.cfg.get("baseline_agents", {}).get("name_aliases", {})
    out = {}
    for t in tickers:
        first = (titles.get(t.upper(), "").replace(",", " ").split() or [""])[0].lower().rstrip(".")
        out[t.upper()] = sorted({n for n in [first, *alias.get(t.upper(), [])] if len(n) >= 3})
    return out


def apply_overrides(inp: Dict[str, Any], sets: List[str]) -> List[str]:
    """--set TICKER.field=value (value parsed as JSON, else text). TICKER may be a stock, SPY, QQQ or 'account'."""
    done = []
    for s in sets:
        target, sep, raw = s.partition("=")
        name, dot, field = target.partition(".")
        if not (sep and dot and field):
            raise ValueError(f"--set needs TICKER.field=value, got {s!r}")
        try:
            val = json.loads(raw)
        except ValueError:
            val = raw
        name = name.upper()
        if name == "ACCOUNT":
            row = inp["account"]
        elif name in inp.get("market", {}):
            row = inp["market"][name]
        else:
            row = next((x for x in inp.get("stocks", []) if x["ticker"] == name), None)
            if row is None:
                raise ValueError(f"--set: {name} is not in today's tickers")
        row[field] = val
        done.append(f"{name}.{field}")
    return done


def candidate_evidence(fx: LiveFetcher, tickers: List[str], mode: str) -> Dict[str, Any]:
    """Headlines and 8-Ks for the tickers the subagents will read (passing candidates only in swing mode)."""
    if not tickers:
        return {"tickers": [], "news": {}, "filings": None}
    days = fx.cfg["sources"]["news"][f"{mode}_lookback_days"]
    return {"tickers": tickers, "news": {t: fx.news(t, days) for t in tickers}, "filings": fx.filings(tickers)}


def request_summary(log: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Dict[str, int]] = {}
    for r in log:
        k = "error" if r["result"].startswith("error") else r["result"]
        out.setdefault(r["source"], {}).setdefault(k, 0)
        out[r["source"]][k] += 1
    return {"by_source": out, "errors": [f"{r['what']}: {r['result']}" for r in log if r["result"].startswith("error")]}
