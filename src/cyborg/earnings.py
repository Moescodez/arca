"""Step 3: earnings tags from SEC 8-K Item 2.02 filings. Dates only: nothing here measures implied volatility.

- POST_EARNINGS: the session the list is for is 1 to 15 sessions after the reaction day of the latest Item 2.02 8-K.
  The reaction day is the first regular session that could trade on the release: the acceptance day when accepted
  before that day's close, otherwise the next session. "IV has crushed" is NOT checked; no option quotes are stored.
- REACTION_DAY: the session the list is for is the reaction day itself.
- Expected next release: an Item 2.02 date from about a year ago plus 364 days (the PRE-EARN rule). It counts as known
  only when it lands 45 to 120 days after the latest release; otherwise the date is UNKNOWN, OVERDUE or UNCERTAIN.
- PRE_EARNINGS_WARNING for an expiry: on when the expected date, less 7 days of tolerance, is on or before the expiry,
  and on whenever the date is not known. A Finnhub calendar date, when available, is a cross-check: the earlier date
  decides and a disagreement of more than 7 days is shown.

EDGAR acceptance times are read as UTC, as the PRE-EARN-DRIFT v1 spec does; a filing without one is read as 17:30 ET on
its filing date. SEC requests carry the owner's User-Agent from .env, which is never printed or stored.
"""
from __future__ import annotations

import json
import time as _time
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from src.cyborg import rules

ET = rules.ET
SUBMISSIONS = "https://data.sec.gov/submissions/"
CLUSTER_DAYS = 21          # two Item 2.02 filings this close are one release (preliminary figures, then results)
MAX_NEXT_GAP_DAYS = 120    # a quarterly reporter's next release is due within about 100 days of the last


def item202_acceptances(blocks: Iterable[Mapping[str, Any]], form: str = "8-K", item: str = "2.02") -> list[datetime]:
    """Acceptance instants (ET, ascending) of the 8-K filings that carry the item. 8-K/A is not counted."""
    out, seen = [], set()
    for b in blocks:
        forms = b.get("form") or []
        n = len(forms)

        def col(key: str) -> list:
            v = b.get(key)
            return v if isinstance(v, list) and len(v) == n else [""] * n
        accn, items, adt, fdate = col("accessionNumber"), col("items"), col("acceptanceDateTime"), col("filingDate")
        for i in range(n):
            if forms[i] != form or item not in {s.strip() for s in str(items[i] or "").split(",")}:
                continue
            key = accn[i] or f"{adt[i]}|{fdate[i]}"
            if key in seen:
                continue
            seen.add(key)
            text = str(adt[i] or "").strip()
            try:
                if text:
                    when = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
                    when = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when
                else:
                    d = date.fromisoformat(str(fdate[i])[:10])
                    when = datetime(d.year, d.month, d.day, 17, 30, tzinfo=ET)
            except ValueError:
                continue                                  # no usable date: never dated from anything else
            out.append(when.astimezone(ET))
    return sorted(out)


def reaction_session(accepted: datetime, cfg: Mapping[str, Any]) -> date:
    """The first regular session that could trade on a release accepted at this instant."""
    local = accepted.astimezone(ET)
    d = local.date()
    if rules.is_session(d, cfg) and local.time() < rules.close_time(d, cfg):
        return d
    return rules.next_session(d, cfg)


def _anchors(dates: list[date]) -> list[date]:
    """One date per release: the last filing of each cluster of filings within 21 days of each other."""
    out: list[date] = []
    for d in sorted(set(dates)):
        if out and (d - out[-1]).days <= CLUSTER_DAYS:
            out[-1] = d
        else:
            out.append(d)
    return out


def tags(acceptances: list[datetime], for_session: date, cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Earnings tags for the session the list is for. Uses only filings accepted before that session's open."""
    e = cfg["earnings"]
    opened = datetime.combine(for_session, time(9, 30), tzinfo=ET)
    known = sorted(a for a in acceptances if a < opened)
    out: dict[str, Any] = {"post_earnings": False, "reaction_day": False, "sessions_since_reaction": None,
                           "last_release": None, "expected_next": None, "expected_status": "UNKNOWN",
                           "expected_note": "no Item 2.02 8-K from about a year ago in the filing history"}
    if not known:
        out["expected_note"] = "no Item 2.02 8-K in the filing history"
        return out
    latest = known[-1]
    out["last_release"] = latest.date().isoformat()
    if latest.date() >= date.fromisoformat(cfg["calendar"]["covered_from"]):
        r = reaction_session(latest, cfg)
        if r <= for_session:
            n = len(rules.sessions(r, for_session, cfg)) - 1
            lo, hi = e["post_earnings_sessions"]
            out.update(sessions_since_reaction=n, reaction_day=n == 0, post_earnings=lo <= n <= hi)
    anchors = _anchors([a.date() for a in known])
    last = anchors[-1]
    cands = sorted(a + timedelta(days=int(e["expected_rule_days"])) for a in anchors
                   if a + timedelta(days=int(e["expected_rule_days"])) > last + timedelta(days=int(e["min_gap_after_last_days"])))
    if not cands:
        return out
    exp = cands[0]
    out["expected_next"] = exp.isoformat()
    if exp > last + timedelta(days=MAX_NEXT_GAP_DAYS):
        out.update(expected_status="UNCERTAIN", expected_note=f"more than {MAX_NEXT_GAP_DAYS} days after the last release: a quarter may be missing from the history")
    elif exp + timedelta(days=int(e["expected_tolerance_days"])) < for_session:
        out.update(expected_status="OVERDUE", expected_note="the expected date has passed without a new Item 2.02 8-K")
    else:
        out.update(expected_status="OK", expected_note=f"last year's release plus {e['expected_rule_days']} days")
    return out


def expiry_warning(tag: Mapping[str, Any], expiry: date, cfg: Mapping[str, Any], cross_check: date | None = None,
                   for_session: date | None = None) -> dict[str, Any]:
    """PRE_EARNINGS_WARNING for one option expiry. On unless a known date puts the release clearly after the expiry."""
    e = cfg["earnings"]
    tol = timedelta(days=int(e["expected_tolerance_days"]))
    exp = date.fromisoformat(tag["expected_next"]) if tag.get("expected_status") == "OK" else None
    if cross_check and for_session and cross_check < for_session:
        cross_check = None                                 # a date already past says nothing about the next release
    out = {"expected_next": exp.isoformat() if exp else None, "cross_check": cross_check.isoformat() if cross_check else None,
           "sources_disagree": bool(exp and cross_check and abs((exp - cross_check).days) > int(e["cross_check_disagreement_days"]))}
    dates = [d for d in (exp, cross_check) if d]
    if not dates:
        return {**out, "warning": True, "reason": f"earnings date not known ({tag.get('expected_status', 'UNKNOWN')}): treat as inside the option's life"}
    first = min(dates)
    basis = "SEC rule" if exp and not cross_check else "Finnhub only; the SEC rule could not date it" if not exp else "earlier of the SEC rule and Finnhub"
    if first - tol <= expiry:
        return {**out, "warning": True, "reason": f"earnings expected about {first.isoformat()} ({basis}), on or before the expiry {expiry.isoformat()}"}
    return {**out, "warning": False, "reason": f"earnings expected about {first.isoformat()} ({basis}), after the expiry {expiry.isoformat()}"}


def dte_window_note(tag: Mapping[str, Any], for_session: date, cfg: Mapping[str, Any], cross_check: date | None = None) -> str:
    """One line for the watchlist: which 21-45 DTE expiries carry the pre-earnings warning."""
    lo, hi = int(cfg["options"]["dte_min"]), int(cfg["options"]["dte_max"])
    near = expiry_warning(tag, for_session + timedelta(days=lo), cfg, cross_check, for_session)
    far = expiry_warning(tag, for_session + timedelta(days=hi), cfg, cross_check, for_session)
    if near["warning"]:
        return "WARNING on every 21-45 DTE expiry: " + near["reason"].split(", on or before")[0]
    if not far["warning"]:
        return "no warning inside 21-45 DTE: " + far["reason"].split(", after the expiry")[0]
    dates = [date.fromisoformat(x) for x in (far["expected_next"], far["cross_check"]) if x]
    edge = min(dates) - timedelta(days=int(cfg["earnings"]["expected_tolerance_days"]))
    return f"WARNING on expiries from {edge.isoformat()}: " + far["reason"].split(", on or before")[0]


# ------------------------------------------------------------------------------------------------ fetching

RETRIES = 3                 # attempts per SEC request: the endpoint sometimes drops or truncates a response (seen 2026-12-07)


def _transient(exc: Exception) -> bool:
    from http.client import HTTPException
    from urllib.error import HTTPError, URLError
    if isinstance(exc, HTTPError):
        return exc.code in (429, 500, 502, 503, 504)
    return isinstance(exc, (HTTPException, ConnectionError, TimeoutError, URLError))


def _patient(http: Callable[[str, str], Any], sleep: Callable[[float], None]) -> Callable[[str, str], Any]:
    """The same request again, at most RETRIES times in all, when the transport drops or truncates the response.
    An answer from the server (a 404, a malformed body) is not asked for again."""
    def get(url: str, ua: str) -> Any:
        for attempt in range(1, RETRIES + 1):
            try:
                return http(url, ua)
            except Exception as exc:
                if attempt == RETRIES or not _transient(exc):
                    raise
                sleep(1.0 * attempt)
    return get


def _blocks(main: Mapping[str, Any], cik10: str, cutoff: date, http: Callable[[str, str], Any], ua: str,
            sleep: Callable[[float], None]) -> tuple[list[Mapping[str, Any]], str | None]:
    filings = main.get("filings") or {}
    blocks = [filings.get("recent") or {}]
    dates = [d for d in (blocks[0].get("filingDate") or []) if d]
    earliest = min(dates) if dates else None
    taken = 0
    for f in filings.get("files") or []:
        if taken >= 3 or (earliest and earliest <= cutoff.isoformat()):
            break
        if str(f.get("filingTo") or "") < cutoff.isoformat():
            continue
        sleep(0.2)
        extra = http(SUBMISSIONS + str(f["name"]), ua)
        blocks.append(extra)
        taken += 1
        more = [d for d in (extra.get("filingDate") or []) if d]
        earliest = min([earliest] + more) if earliest and more else earliest or (min(more) if more else None)
    return blocks, earliest


def fetch(tickers: Iterable[str], reference: Mapping[str, Mapping[str, Any]], cfg: Mapping[str, Any], *, cache: Path,
          now: datetime | None = None, http: Callable[[str, str], Any] | None = None, ua: str | None = None,
          sleep: Callable[[float], None] = _time.sleep) -> dict[str, dict[str, Any]]:
    """Item 2.02 acceptance times per ticker, from SEC EDGAR (public). Cached per ticker; errors never echo the request."""
    from src.desk import sec_events
    now = now or datetime.now(timezone.utc)
    ua = ua or sec_events.user_agent()
    http = _patient(http or sec_events._http_json, sleep)
    cutoff = now.date() - timedelta(days=int(cfg["earnings"]["history_days"]))
    out: dict[str, dict[str, Any]] = {}
    for t in [str(x).upper() for x in tickers]:
        path = Path(cache) / f"{t}.json"
        if path.exists():
            saved = json.loads(path.read_text())
            age = (now - datetime.fromisoformat(saved["fetched_utc"])).total_seconds() / 3600
            if 0 <= age < float(cfg["earnings"]["cache_hours"]):
                out[t] = saved
                continue
        cik = str((reference.get(t) or {}).get("cik") or "").strip()
        if not ua:
            out[t] = {"ticker": t, "status": "NOT_CONFIGURED", "acceptances": []}
            continue
        if not cik.isdigit():
            out[t] = {"ticker": t, "status": "NO_CIK", "acceptances": []}
            continue
        cik10 = f"{int(cik):010d}"
        try:
            main = http(f"{SUBMISSIONS}CIK{cik10}.json", ua)
            blocks, earliest = _blocks(main, cik10, cutoff, http, ua, sleep)
        except Exception as exc:                        # never echo the request: it carries the User-Agent
            out[t] = {"ticker": t, "status": f"ERROR: {type(exc).__name__}", "acceptances": []}
            sleep(0.2)
            continue
        row = {"ticker": t, "cik": cik10, "status": "OK", "fetched_utc": now.isoformat(), "coverage_from": earliest,
               "acceptances": [a.isoformat() for a in item202_acceptances(blocks, cfg["earnings"]["form"], cfg["earnings"]["item"])]}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(row))
        out[t] = row
        sleep(0.2)
    return out


def finnhub_next(ticker: str, today: date, *, key: str | None = None, get: Callable[..., Any] | None = None) -> date | None:
    """Finnhub's next scheduled earnings date within 120 days, or None. A cross-check only; any failure returns None."""
    try:
        if key is None:
            from dotenv import dotenv_values
            key = (dotenv_values(rules.ROOT / ".env").get("FINNHUB_API_KEY") or "").strip()
        if not key:
            return None
        if get is None:
            import requests
            get = lambda url, params: requests.get(url, params=params, timeout=15).json()   # noqa: E731
        payload = get("https://finnhub.io/api/v1/calendar/earnings",
                      {"symbol": ticker.upper(), "from": today.isoformat(), "to": (today + timedelta(days=120)).isoformat(), "token": key})
        dates = sorted(date.fromisoformat(str(r["date"])[:10]) for r in (payload.get("earningsCalendar") or [])
                       if str(r.get("symbol", "")).upper() == ticker.upper() and r.get("date"))
        return next((d for d in dates if d >= today), None)
    except Exception:                                   # never echo the request: it carries the key
        return None
