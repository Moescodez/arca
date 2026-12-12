"""SEC 8-K event-risk context for the Desk (read-only; shown, not stored).

For the watched Nasdaq-100 heavyweights, lists 8-K filings dated today or the previous weekday and flags the
high-impact items (earnings 2.02, officer change 5.02, impairment 2.06, delisting 3.01, non-reliance 4.02,
bankruptcy 1.03, cyber incident 1.05, change in control 5.01). The checklist shows them as WARNINGS: never a block,
never a signal.

SEC fair access requires a User-Agent naming the requester with a contact email. It is read from .env: SEC_EDGAR_USER_AGENT,
the name the rest of the project uses, or the older SEC_USER_AGENT. The owner sets it; it is never printed, returned,
logged or stored here. Without it the module reports NOT_CONFIGURED and makes no request.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/desk_sec_events_v1.json"
CACHE = ROOT / "data/desk/sec_cache/company_tickers.json"
ET = ZoneInfo("America/New_York")
CACHE_DAYS = 7
USER_AGENT_ENV = ("SEC_EDGAR_USER_AGENT", "SEC_USER_AGENT")   # first one set wins (fixed 2026-12-05: only the second was read)


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def user_agent() -> Optional[str]:
    try:
        from dotenv import dotenv_values
    except ImportError:
        return None
    env = dotenv_values(ROOT / ".env")
    for name in USER_AGENT_ENV:
        ua = (env.get(name) or "").strip()
        if "@" in ua and " " in ua:
            return ua
    return None


def previous_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def classify(items: str, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for code in [c.strip() for c in (items or "").split(",") if c.strip()]:
        high = code in cfg["high_impact_items"]
        label = cfg["high_impact_items"].get(code) or cfg["other_items"].get(code) or "unlisted item"
        out.append({"item": code, "label": label, "high_impact": high})
    return out


def recent_filings(ticker: str, cik: int, submissions: Dict[str, Any], today: date, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    r = (submissions.get("filings") or {}).get("recent") or {}
    since = previous_weekday(today).isoformat()
    out = []
    for k, form in enumerate(r.get("form", [])):
        if form not in cfg["forms"]:
            continue
        filed = r["filingDate"][k]
        if not (since <= filed <= today.isoformat()):
            continue
        items = classify((r.get("items") or [""] * len(r["form"]))[k], cfg)
        acc = r["accessionNumber"][k]
        doc = (r.get("primaryDocument") or [""] * len(r["form"]))[k]
        out.append({"ticker": ticker, "form": form, "filing_date": filed,
                    "acceptance_datetime_as_given": (r.get("acceptanceDateTime") or [None] * len(r["form"]))[k],
                    "items": items, "high_impact": any(i["high_impact"] for i in items),
                    "link": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}" if doc else None})
    return out


def _http_json(url: str, ua: str, attempts: int = 2) -> Any:
    """gzip transfer, plus one retry on a truncated body. Seen 2026-12-11: the uncompressed chunked reply for large filers
    (NVDA, AVGO, META, AMZN) was cut at ~149 KB (http.client.IncompleteRead); the gzip reply (26 KB, Content-Length) was whole."""
    import gzip
    import http.client
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip", "Accept": "application/json"})
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    body = gzip.decompress(body)
                return json.loads(body.decode("utf-8"))
        except http.client.IncompleteRead:
            if i == attempts - 1:
                raise
            time.sleep(1.0)


def ticker_map(ua: str, http: Callable[[str, str], Any], cfg: Dict[str, Any], now: datetime, cache: Path = CACHE) -> Dict[str, int]:
    fresh = cache.exists() and (now.timestamp() - cache.stat().st_mtime) < CACHE_DAYS * 86400
    if fresh:
        raw = json.loads(cache.read_text())
    else:
        raw = http(cfg["sec_access"]["ticker_map_url"], ua)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(raw))
    return {str(v["ticker"]).upper(): int(v["cik_str"]) for v in raw.values()}


def fetch(tickers: Optional[List[str]] = None, now: Optional[datetime] = None, *, http: Optional[Callable[[str, str], Any]] = None,
          ua: Optional[str] = None, config: Optional[Dict[str, Any]] = None, cache: Path = CACHE) -> Dict[str, Any]:
    cfg = config or load_config()
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ET).date()
    ua = ua or user_agent()
    base = {"label": cfg["label"], "storage": cfg["storage"], "as_of_et": now.astimezone(ET).isoformat(timespec="minutes"),
            "window": [previous_weekday(today).isoformat(), today.isoformat()]}
    if not ua:
        return {**base, "status": "NOT_CONFIGURED",
                "message": "Add SEC_EDGAR_USER_AGENT (or the older SEC_USER_AGENT) to .env yourself: your name and a contact email, for example "
                           "'Firstname Lastname you@example.com' (an SEC fair-access rule). Nothing was requested."}
    http = http or _http_json
    tickers = [t.upper() for t in (tickers or cfg["watch"]["tickers"])]
    gap = 1.0 / cfg["sec_access"]["max_requests_per_second"]
    filings, errors = [], []
    try:
        ciks = ticker_map(ua, http, cfg, now, cache)
    except Exception as exc:  # never echo the request (it carries the User-Agent)
        return {**base, "status": "ERROR", "errors": [f"ticker map: {type(exc).__name__}"]}
    for t in tickers:
        cik = ciks.get(t)
        if cik is None:
            errors.append(f"{t}: no CIK in SEC's ticker map")
            continue
        try:
            sub = http(cfg["sec_access"]["submissions_url"].format(cik10=f"{cik:010d}"), ua)
            filings += recent_filings(t, cik, sub, today, cfg)
        except Exception as exc:
            errors.append(f"{t}: {type(exc).__name__}")
        time.sleep(gap)
    high = [f for f in filings if f["high_impact"]]
    warnings = [f"{f['ticker']} 8-K {f['filing_date']}: " + ", ".join(f"{i['item']} {i['label']}" for i in f["items"] if i["high_impact"])
                for f in high]
    return {**base, "status": "OK" if not errors else "PARTIAL", "tickers": tickers, "filings": filings,
            "high_impact_count": len(high), "warnings": warnings, "errors": errors,
            "reading": "Context only: a filing says what a company disclosed, not what the price will do."}
