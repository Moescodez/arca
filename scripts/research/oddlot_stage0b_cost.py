"""ODDLOT-TENDER-v1 stage 0b: free Databento quote for the session-s daily bars (owner-approved 2026-12-10, no download).

    .venv/bin/python scripts/research/oddlot_stage0b_cost.py

Stage 0b applies the entry filter (the session-s close must be at most floor × 0.99) and reads the session-s close only.
For events whose session s falls before 2024-12-09 (before Massive's grouped daily coverage), it prices one ohlcv-1d bar
per event from the listing venue's Databento dataset. NYSE goes to XNYS.PILLAR, Nasdaq to XNAS.ITCH and NYSE American
to XASE.PILLAR.

It calls only the free metadata endpoints get_cost, get_billable_size, get_dataset_condition and list_datasets. Nothing
is delivered or bought. Every requested date goes through protected.assert_permitted_each. The key is read from .env
and never printed.

Session s is the first full regular session after EDGAR acceptance. An acceptance before 09:30 ET on a session day is
that day; any later acceptance is the next session. The NYSE holiday rules and unscheduled closures come from
tlt_monthend_calendar_check.

Output: reports/research/oddlot_tender_v1/stage0b/DATABENTO_QUOTE.json (gitignored).
"""
from __future__ import annotations

import csv
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

import oddlot_blind_terms as BT  # noqa: E402
import tlt_monthend_calendar_check as CAL  # noqa: E402
from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import assert_permitted_each  # noqa: E402

TERMS = ROOT / "docs/research/oddlot_tender_v1/BLIND_TERMS_v2.csv"
OUT = ROOT / "reports/research/oddlot_tender_v1/stage0b/DATABENTO_QUOTE.json"
MASSIVE_FROM = date(2024, 12, 9)
FREE = ("metadata.get_cost", "metadata.get_billable_size", "metadata.get_dataset_condition", "metadata.list_datasets")


def is_session(d: date) -> bool:
    return d.weekday() < 5 and not CAL.is_holiday(d.year, d.month, d.day) and d.isoformat() not in CAL.UNSCHEDULED


def session_s(acceptance_et: str) -> date:
    t = datetime.fromisoformat(acceptance_et)
    d = t.date()
    if is_session(d) and (t.hour, t.minute) < (9, 30):
        return d
    d += timedelta(days=1)
    while not is_session(d):
        d += timedelta(days=1)
    return d


# Listing decided by hand from the original offer documents, quoted (universe rule: NYSE, Nasdaq or NYSE American).
UNIVERSE_OVERRIDES = {
    "0001047469-20-001754": ("XNYS.PILLAR", "AT", 'listed ... on the Toronto Stock Exchange (the "TSX") under the symbol "ATP" '
                                                  'and on the New York Stock Exchange (the "NYSE") under the symbol "AT"'),
    "0001104659-25-086677": ("OTC", "", "The ADSs are not listed on any securities exchange, are traded over-the-counter and "
                                        "quoted on the Pink Limited Market"),
}


def venue(row: dict) -> str:
    """US listing venue from the coded exchange. For a TSX-first row, use the original documents' own US listing sentence."""
    ex = row["exchange"]
    if ex.startswith(("OTC",)):
        return "OTC"
    if ex in ("TSX", "Toronto Stock Exchange"):
        if row["us_exchange_stated"] != "True":
            return "NO_US_LISTING"
        t = BT.offer_text(BT.S0.RAW / "docs" / row["adsh"].replace("-", ""))
        m = re.search(r"(?:listed|traded)\s+on\s+(?:the\s+)?(New York Stock Exchange|NYSE American|NYSE|Nasdaq|NASDAQ)", t)
        ex = m.group(1) if m else ""
    if re.search(r"american|mkt|amex", ex, re.I):
        return "XASE.PILLAR"
    if re.search(r"nasdaq", ex, re.I):
        return "XNAS.ITCH"
    if re.search(r"new york|nyse", ex, re.I):
        return "XNYS.PILLAR"
    return "UNKNOWN"


def meta(k: str, endpoint: str, params: dict):
    if endpoint not in FREE:
        raise SystemExit(f"refused: {endpoint} is not a free metadata endpoint")
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), params=params, timeout=120)
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        return {"error": r.status_code, "detail": r.text[:200]}
    return {"error": "repeated failures"}


def main() -> None:
    k = key()
    rows = list(csv.DictReader(TERMS.open()))
    datasets = meta(k, "metadata.list_datasets", {})
    events, excluded = [], []
    for r in rows:
        v = venue(r)
        if r["adsh"] in UNIVERSE_OVERRIDES:
            v, tick, _why = UNIVERSE_OVERRIDES[r["adsh"]]
            r = {**r, "ticker": tick or r["ticker"]}
        if v in ("OTC", "NO_US_LISTING", "UNKNOWN"):
            excluded.append({"adsh": r["adsh"], "company": r["company"], "reason": v})
            continue
        s = session_s(r["acceptance_et"])
        assert_permitted_each([r["ticker"]], s, s)
        events.append({"adsh": r["adsh"], "company": r["company"], "ticker": r["ticker"], "security": r["security"],
                       "session_s": s.isoformat(), "dataset": v, "source": "databento" if s < MASSIVE_FROM else "massive_held"})
    quote, total, total_bytes = [], 0.0, 0
    for e in events:
        if e["source"] != "databento":
            continue
        s = date.fromisoformat(e["session_s"])
        p = {"dataset": e["dataset"], "symbols": e["ticker"], "schema": "ohlcv-1d", "stype_in": "raw_symbol",
             "start": s.isoformat(), "end": (s + timedelta(days=1)).isoformat()}
        cost, size = meta(k, "metadata.get_cost", p), meta(k, "metadata.get_billable_size", p)
        cond = meta(k, "metadata.get_dataset_condition", {"dataset": e["dataset"], "start_date": s.isoformat(),
                                                          "end_date": s.isoformat()})
        e.update(cost_usd=cost, billable_bytes=size, condition=cond)
        if isinstance(cost, (int, float)):
            total += float(cost)
        if isinstance(size, int):
            total_bytes += size
        quote.append(e)
    out = {"study": "ODDLOT-TENDER-v1", "stage": "0b quote", "free_endpoints_only": True, "delivered": False,
           "schema": "ohlcv-1d", "datasets_available": [d for d in ("XNYS.PILLAR", "XNAS.ITCH", "XASE.PILLAR")
                                                         if isinstance(datasets, list) and d in datasets],
           "events_total": len(events), "events_databento": len(quote),
           "events_massive_held": sum(e["source"] == "massive_held" for e in events),
           "excluded_before_quote": excluded, "total_cost_usd": round(total, 6), "total_billable_bytes": total_bytes,
           "per_dataset": {d: {"events": sum(q["dataset"] == d for q in quote),
                               "cost_usd": round(sum(float(q["cost_usd"]) for q in quote
                                                     if q["dataset"] == d and isinstance(q["cost_usd"], (int, float))), 6)}
                           for d in sorted({q["dataset"] for q in quote})},
           "quote_errors": [q for q in quote if not isinstance(q["cost_usd"], (int, float))],
           "degraded_or_pending": [{"ticker": q["ticker"], "date": q["session_s"], "condition": q["condition"]} for q in quote
                                   if isinstance(q["condition"], list) and any(c.get("condition") != "available"
                                                                               for c in q["condition"])],
           "events": events, "quoted_at": datetime.now().astimezone().isoformat()}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({k2: out[k2] for k2 in ("datasets_available", "events_total", "events_databento", "events_massive_held",
                                             "total_cost_usd", "total_billable_bytes", "per_dataset")}, indent=2))
    print("excluded:", [(x["company"][:24], x["reason"]) for x in excluded])
    print("quote_errors:", [(q["ticker"], q["dataset"], q["session_s"], q["cost_usd"]) for q in out["quote_errors"]])
    print("degraded_or_pending:", out["degraded_or_pending"][:10])


if __name__ == "__main__":
    main()
