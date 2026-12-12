#!/usr/bin/env python3
"""Candidate B execution check: Databento metadata.get_cost ONLY for MGC/GC quote data around Tier 1 releases.

No market data is requested or delivered: the only endpoints called are metadata.get_cost, which is free. The key is
read from .env and never printed. Design fixed in DESIGN before any query; output written to
reports/futures/claude_research/gold_event_quotes_cost_v1/cost.json. Nothing is purchased; an acquisition would need
its own registered plan and the owner's approval.

    .venv/bin/python scripts/gold/databento_event_quotes_cost.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from src.backtest.gold import hist_calendar as hc  # noqa: E402

BASE = "https://hist.databento.com/v0"
DATASET = "GLBX.MDP3"
OUT = ROOT / "reports/futures/claude_research/gold_event_quotes_cost_v1"
ET = ZoneInfo("America/New_York")
PERIOD = ("2019-01-02", "2024-10-31")          # the Databento plan's validation partition; never 2024-11 onward, never 2026
# Scheduled FOMC statement days, 14:00 ET, from federalreserve.gov (fomchistorical2019/2020.htm, fomccalendars.htm), read
# 2026-11-07. Unscheduled actions (2019-10-11, 2020-03-03, 2020-03-15 and the March 2020 notation votes) are excluded.
FOMC = ["2019-01-30", "2019-03-20", "2019-05-01", "2019-06-19", "2019-07-31", "2019-09-18", "2019-10-30", "2019-12-11",
        "2020-01-29", "2020-04-29", "2020-06-10", "2020-07-29", "2020-09-16", "2020-11-05", "2020-12-16",
        "2021-01-27", "2021-03-17", "2021-04-28", "2021-06-16", "2021-07-28", "2021-09-22", "2021-11-03", "2021-12-15",
        "2022-01-26", "2022-03-16", "2022-05-04", "2022-06-15", "2022-07-27", "2022-09-21", "2022-11-02", "2022-12-14",
        "2023-02-01", "2023-03-22", "2023-05-03", "2023-06-14", "2023-07-26", "2023-09-20", "2023-11-01", "2023-12-13",
        "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18"]
DESIGN = {
    "purpose": "Price the execution evidence for candidate B (continuation after Tier 1 releases, entry after Topstep's T+5 window): "
               "quoted spread, depth and effective spread for MGC around releases against matched quiet controls",
    "events": {"NFP and CPI": "08:30 ET, dates from GOLD-RELEASE-CALENDAR-v3 (BLS archives)", "FOMC": "14:00 ET, scheduled statements only (list above)",
               "PPI": "not included: no verified date list in Arca"},
    "window": "T-10 to T+65 minutes (75 minutes)",
    "controls": "same clock window on the same weekday one week earlier; two weeks earlier if that day is an event or holiday-rule day",
    "symbols": "parent symbology MGC.FUT (and GC.FUT on a sample): all expiries and spreads, so the cost is an upper bound",
    "schemas": {"tbbo": "every trade with the top of book just before it (effective spread and slippage): all windows, MGC",
                "bbo-1s": "top of book each second (quoted spread, depth): every 6th event and its control, MGC",
                "mbp-1": "every top-of-book update: same sample, MGC, for comparison",
                "GC tbbo": "same sample, GC, for the GC-proxy comparison"},
    "period": PERIOD, "endpoint": "metadata.get_cost only",
}


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("⚠️ DATABENTO_API_KEY is not in .env")
    return k


def window(day: str, hhmm: str) -> tuple[str, str]:
    t = datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=ET)
    a, b = (t - timedelta(minutes=10)).astimezone(timezone.utc), (t + timedelta(minutes=65)).astimezone(timezone.utc)
    return a.strftime("%Y-%m-%dT%H:%M:%SZ"), b.strftime("%Y-%m-%dT%H:%M:%SZ")


def events() -> list[dict]:
    a, b = PERIOD
    out = [{"kind": "NFP", "day": d, "time": "08:30"} for d in hc.EMPLOYMENT_SITUATION if a <= d <= b]
    out += [{"kind": "CPI", "day": d, "time": "08:30"} for d in hc.CPI if a <= d <= b]
    out += [{"kind": "FOMC", "day": d, "time": "14:00"} for d in FOMC if a <= d <= b]
    return sorted(out, key=lambda e: (e["day"], e["time"]))


def control(e: dict, busy: set[str], excluded: set[str]) -> str | None:
    for weeks in (1, 2):
        d = (date.fromisoformat(e["day"]) - timedelta(weeks=weeks)).isoformat()
        if d >= PERIOD[0] and d not in busy and d not in excluded:
            return d
    return None


CACHE = OUT / "cost_cache.json"      # resumable: get_cost answers already received (free metadata), keyed by query


def get_cost(k: str, symbol: str, schema: str, start: str, end: str, cache: dict) -> float:
    key_ = f"{symbol}|{schema}|{start}|{end}"
    if key_ in cache:
        return cache[key_]
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/metadata.get_cost", auth=(k, ""), timeout=120,
                             params={"dataset": DATASET, "symbols": symbol, "schema": schema, "start": start, "end": end, "stype_in": "parent"})
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            cache[key_] = float(r.json())
            if len(cache) % 20 == 0:
                CACHE.write_text(json.dumps(cache))
            return cache[key_]
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        raise SystemExit(f"⚠️ cost query failed: HTTP {r.status_code} {r.text[:200]}")
    CACHE.write_text(json.dumps(cache))
    raise SystemExit("⚠️ repeated failures; progress cached, rerun to resume")


def main() -> int:
    k = key()
    ev = events()
    for e in ev:
        if not (PERIOD[0] <= e["day"] <= PERIOD[1]) or e["day"].startswith("2026"):
            raise SystemExit("⚠️ date outside the permitted period")
    busy = {e["day"] for e in ev}
    excluded = set(hc.excluded_sessions(PERIOD[0], PERIOD[1]))
    rows = []
    OUT.mkdir(parents=True, exist_ok=True)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    for i, e in enumerate(ev):
        c = control(e, busy, excluded)
        sample = i % 6 == 0
        for role, day in (("event", e["day"]), ("control", c)):
            if day is None:
                continue
            s, t = window(day, e["time"])
            jobs = [("MGC.FUT", "tbbo")] + ([("MGC.FUT", "bbo-1s"), ("MGC.FUT", "mbp-1"), ("GC.FUT", "tbbo")] if sample else [])
            for sym, schema in jobs:
                rows.append({"event": e["kind"], "event_day": e["day"], "role": role, "day": day, "start": s, "end": t, "symbol": sym,
                             "schema": schema, "sample": sample, "usd": get_cost(k, sym, schema, s, t, cache)})
                time.sleep(0.05)
    def total(sym, schema, role=None):
        return sum(r["usd"] for r in rows if r["symbol"] == sym and r["schema"] == schema and (role is None or r["role"] == role))
    n_windows = sum(1 for r in rows if r["symbol"] == "MGC.FUT" and r["schema"] == "tbbo")
    n_sample = sum(1 for r in rows if r["symbol"] == "MGC.FUT" and r["schema"] == "bbo-1s")
    scale = n_windows / n_sample if n_sample else float("nan")
    summary = {"events": {kind: sum(1 for e in ev if e["kind"] == kind) for kind in ("NFP", "CPI", "FOMC")}, "windows_priced": n_windows,
               "sample_windows": n_sample, "MGC_tbbo_all_windows_usd": total("MGC.FUT", "tbbo"),
               "MGC_tbbo_events_only_usd": total("MGC.FUT", "tbbo", "event"),
               "MGC_bbo_1s_extrapolated_usd": total("MGC.FUT", "bbo-1s") * scale, "MGC_mbp_1_extrapolated_usd": total("MGC.FUT", "mbp-1") * scale,
               "GC_tbbo_extrapolated_usd": total("GC.FUT", "tbbo") * scale, "extrapolation_factor": scale}
    out = {"design": DESIGN, "fomc_dates": FOMC, "queried_at": datetime.now(timezone.utc).isoformat(), "summary": summary, "rows": rows,
           "note": "metadata.get_cost only; no market data requested or delivered; nothing purchased"}
    CACHE.write_text(json.dumps(cache))
    p = OUT / "cost.json"
    p.write_text(json.dumps(out, indent=2) + "\n")
    (OUT / "cost.sha256").write_text(hashlib.sha256(p.read_bytes()).hexdigest() + "\n")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
