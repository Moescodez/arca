"""Massive Currencies: spot gold C:XAUUSD 1-minute aggregates, a bounded sample of whole trading days.

Terms, checked 2026-11-10:
- Massive Market Data Terms and Individuals Terms (both updated 2026-11-03): personal, non-business use; storing
  and using the data with tools of your choice is allowed; no redistribution.
- Forex is not CME data, so the CME Subscriber Addendum pass-through (MDT §4.3) does not apply.
- Currencies Basic is listed at $0: 5 API calls a minute, 2 years of history, end-of-day data, minute aggregates.
  Massive's FAQ names spot gold C:XAUUSD.
- Project rule (CLAUDE.md): Massive downloads only what a registered study needs. This adapter therefore fetches
  only sessions named by a registered plan (`registered_sessions`: the 8-session sample plan, then the owner's
  2-year plan of 2026-11-10). With no plan, it plans nothing.
- Account entitlement is not assumed. A 401/403 (NOT_AUTHORIZED) stops the run with nothing stored.

Data semantics, per Massive's docs:
- Bars are built from quoted bid/ask prices, not trades. Whether bid, ask or mid is used is undocumented.
- `v` and `n` are not exchange volume.
- `t` is the window start, in UTC milliseconds.
So these are indicative quote-based bars: no spread, no depth, no exchange volume.

The API key comes from the environment (.env) at request time only. It travels in a request parameter added by
core._fetch and is never stored in a chunk, receipt, log or error message.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.data_acquisition import core

ET = ZoneInfo("America/New_York")
TICKER = "C:XAUUSD"
URL = "https://api.massive.com/v2/aggs/ticker/C:XAUUSD/range/1/minute/{start}/{end}"
# The registered sample: whole CME-style trading days (18:00 ET the evening before to 17:00 ET), all inside MGC's
# admitted 2025 development partition, so the two instruments can be compared minute by minute.
SAMPLE_SESSIONS = ("2025-01-08", "2025-03-04", "2025-03-12", "2025-04-07", "2025-07-03", "2025-09-17", "2025-11-04",
                   "2025-12-24")


PLAN_PREFIX = "DATA-MASSIVE_FX-XAUUSD-"


def registered_sessions(rows: list[dict] | None = None) -> tuple[str, ...]:
    """Every session named by a registered XAUUSD plan (research_decision DATA-MASSIVE_FX-XAUUSD-*-PLAN-v*). Massive
    downloads are limited to what a registered study needs (CLAUDE.md), so with no plan nothing is fetched."""
    if rows is None:
        from src.research.experiment_registry import read_registry
        rows = read_registry()
    out = set()
    for r in rows:
        name = r.get("name", "")
        if r.get("event_type") == "research_decision" and name.startswith(PLAN_PREFIX) and "-PLAN-v" in name:
            out.update(r.get("payload", {}).get("sessions", []))
    return tuple(sorted(out))


def session_window(session: date) -> tuple[int, int]:
    start = datetime.combine(session - timedelta(days=1), time(18, 0), tzinfo=ET)
    end = datetime.combine(session, time(17, 0), tzinfo=ET)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1


class MassiveFxGold:
    NAME, VERSION = "massive_fx", "1"
    min_interval_s = 13.0                                    # 5 calls a minute on Currencies Basic
    TERMS = core.Terms(
        provider="Massive (formerly Polygon.io), Currencies", status="PERMITTED", checked="2026-11-10",
        sources=("https://massive.com/legal/market-data-terms-of-service", "https://massive.com/legal/individuals-terms-of-service",
                 "https://massive.com/currencies", "https://massive.com/docs/rest/forex/aggregates/custom-bars"),
        summary=("personal non-business use with tools of your choice; forex carries no CME pass-through; "
                 "Currencies Basic $0; bounded to a registered sample (CLAUDE.md)"))

    def __init__(self, sessions: tuple[str, ...] | None = None):
        self.sessions = sessions if sessions is not None else registered_sessions()

    def request_secrets(self) -> dict:
        key = os.environ.get("MASSIVE_API_KEY") or os.environ.get("POLYGON_API_KEY")
        if not key:
            env = core.ROOT / ".env"
            if env.exists():
                for line in env.read_text().splitlines():
                    k, _, v = line.partition("=")
                    if k.strip() in ("MASSIVE_API_KEY", "POLYGON_API_KEY") and v.strip():
                        key = v.strip().strip("'\"")
                        break
        if not key:
            raise core.Refused("no Massive API key in the environment or .env")
        return {"params": {"apiKey": key}}

    def plan(self, instrument: str, start: date, end: date) -> list[core.Chunk]:
        if instrument != "XAUUSD":
            raise core.Refused("this adapter fetches spot gold only")
        out = []
        for s in self.sessions:
            d = date.fromisoformat(s)
            if not (start <= d <= end):
                continue
            a, b = session_window(d)
            out.append(core.Chunk(key=f"XAUUSD_{s}", url=URL.format(start=a, end=b), instrument="XAUUSD",
                                  start=d - timedelta(days=1), end=d, suffix=".json", est_bytes=200_000,
                                  params={"adjusted": "true", "sort": "asc", "limit": "50000"}))
        return out

    def check(self, raw: bytes, chunk: core.Chunk) -> dict:
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"not JSON: {exc}") from exc
        if body.get("status") not in ("OK", "DELAYED"):
            raise ValueError(f"provider status {body.get('status')}")
        if body.get("ticker") != TICKER:
            raise ValueError(f"ticker {body.get('ticker')}")
        rows = body.get("results") or []
        if body.get("next_url"):
            raise ValueError("paginated: the response is incomplete")
        if body.get("resultsCount") is not None and body["resultsCount"] != len(rows):
            raise ValueError("resultsCount does not match the rows returned")
        a = int(chunk.url.rsplit("/", 2)[1])
        b = int(chunk.url.rsplit("/", 1)[1])
        ts = [r["t"] for r in rows]
        if ts != sorted(ts) or len(ts) != len(set(ts)):
            raise ValueError("timestamps out of order or duplicated")
        if ts and (ts[0] < a or ts[-1] > b):
            raise ValueError("bars outside the requested window")
        for r in rows:
            if not (r["l"] <= min(r["o"], r["c"]) and r["h"] >= max(r["o"], r["c"]) and 100 < r["l"] and r["h"] < 100_000):
                raise ValueError(f"impossible bar at {r['t']}")
            if r["t"] % 60_000:
                raise ValueError(f"bar not on a minute boundary at {r['t']}")
        first = datetime.fromtimestamp(ts[0] / 1000, ET).date().isoformat() if ts else None
        last = datetime.fromtimestamp(ts[-1] / 1000, ET).date().isoformat() if ts else None
        return {"rows": len(rows), "first": first, "last": last, "first_ms": ts[0] if ts else None,
                "last_ms": ts[-1] if ts else None}
