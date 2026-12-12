#!/usr/bin/env python3
"""GC and MGC 2010-06 to 2018-06 on Databento: metadata ONLY (dataset range, cost, billable size). No bar is requested.

Owner approval 2026-11-10: "Approve cost query" (the next action named in docs/xauusd/ROUND_R1_RESULT.md). Purpose:
price the only unspent gold history under the existing Databento agreement, before any new gold hypothesis is
specified. Nothing is bought, fetched or registered as an acquisition. The key is read from .env and never printed.

Window: sessions 2010-06-07 (the dataset opens 2010-06-06) to 2018-06-29. It ends before 2018-07-02, where the
already-used GC/MGC history (warm-up and the validation consumed by G3-QUIET v2) begins; a guard refuses any overlap.
Shape: calendar-year windows bounded at 22:00Z session edges, each with the liquid-month (G J M Q Z) contracts delivering
from its start month to 14 months on, as the 2018-2024 fetch was built; plus the parents GC.FUT and MGC.FUT as an upper
bound. Output: reports/futures/claude_research/gold_gc_pre2018_cost_v1/cost.json.

    .venv/bin/python scripts/gold/gc_pre2018_cost.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BASE = "https://hist.databento.com/v0"
ALLOWED = ("metadata.get_dataset_range", "metadata.get_cost", "metadata.get_billable_size")   # metadata only
DATASET = "GLBX.MDP3"
FIRST_SESSION, LAST_SESSION = "2010-06-07", "2018-06-29"
USED_FROM = "2018-07-02"                     # GOLD-MGC/GC-HIST partitions start here; never overlapped
SCHEMAS = ("ohlcv-1m", "definition")
LIQUID = "GJMQZ"
MONTH = {"G": 2, "J": 4, "M": 6, "Q": 8, "Z": 12}
OUT = ROOT / "reports/futures/claude_research/gold_gc_pre2018_cost_v1"
APPROVAL = {"date": "2026-11-10", "text": "Approve cost query", "scope": "free metadata-only cost query; nothing bought or fetched"}


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("DATABENTO_API_KEY is not in .env")
    return k


def call(k: str, endpoint: str, params: dict):
    """(value, None) or (None, short error). Never prints the key; error text is the vendor's message only."""
    if endpoint not in ALLOWED:
        raise SystemExit(f"refused: {endpoint} is not on the metadata allow list")
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), timeout=120, params={"dataset": DATASET, **params})
        except requests.exceptions.RequestException as exc:
            time.sleep(2 ** attempt)
            last = type(exc).__name__
            continue
        if r.status_code == 200:
            return r.json(), None
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            last = f"HTTP {r.status_code}"
            continue
        return None, f"HTTP {r.status_code}: {r.text[:240]}"
    return None, f"repeated failures ({last})"


def window_utc(a: str, b: str) -> tuple[str, str]:
    """Sessions a..b inclusive to [start, end) in UTC, bounded at 22:00Z (as scripts/gold/databento_mgc.py)."""
    return (date.fromisoformat(a) - timedelta(days=1)).isoformat() + "T22:00:00Z", date.fromisoformat(b).isoformat() + "T22:00:00Z"


def contracts(root: str, lo: str, hi: str) -> list[str]:
    """Liquid-month contracts delivering from lo's month to 14 months after hi's month (one-digit year, 2010s)."""
    m0 = (int(lo[:4]), int(lo[5:7]))
    m1 = (int(hi[:4]) + (int(hi[5:7]) + 13) // 12, (int(hi[5:7]) + 13) % 12 + 1)
    out = []
    for y in range(m0[0], m1[0] + 1):
        for m in LIQUID:
            if m0 <= (y, MONTH[m]) <= m1:
                out.append(f"{root}{m}{y % 10}")
    return out


def chunks() -> list[tuple[str, str]]:
    out = []
    for y in range(int(FIRST_SESSION[:4]), int(LAST_SESSION[:4]) + 1):
        out.append((max(FIRST_SESSION, f"{y}-01-01"), min(LAST_SESSION, f"{y}-12-31")))
    return out


def main() -> int:
    if LAST_SESSION >= USED_FROM:
        raise SystemExit("refused: the window overlaps the already-used 2018-07 onward history")
    k = key()
    rng, err = call(k, "metadata.get_dataset_range", {})
    rows = []
    for root in ("GC", "MGC"):
        for lo, hi in chunks():
            syms = contracts(root, lo, hi)
            start, end = window_utc(lo, hi)
            for schema in SCHEMAS:
                p = {"symbols": ",".join(syms), "schema": schema, "start": start, "end": end, "stype_in": "raw_symbol"}
                usd, e1 = call(k, "metadata.get_cost", p)
                size, e2 = call(k, "metadata.get_billable_size", p)
                rows.append({"root": root, "kind": "contracts", "sessions": [lo, hi], "schema": schema, "symbols": syms, "start": start, "end": end,
                             "usd": usd, "billable_bytes": size, "error": e1 or e2})
                time.sleep(0.1)
        start, end = window_utc(FIRST_SESSION, LAST_SESSION)
        for schema in SCHEMAS:
            p = {"symbols": f"{root}.FUT", "schema": schema, "start": start, "end": end, "stype_in": "parent"}
            usd, e1 = call(k, "metadata.get_cost", p)
            size, e2 = call(k, "metadata.get_billable_size", p)
            rows.append({"root": root, "kind": "parent", "sessions": [FIRST_SESSION, LAST_SESSION], "schema": schema, "symbols": [f"{root}.FUT"],
                         "start": start, "end": end, "usd": usd, "billable_bytes": size, "error": e1 or e2})

    def total(root, kind):
        sel = [r for r in rows if r["root"] == root and r["kind"] == kind]
        ok = [r for r in sel if r["usd"] is not None]
        return {"usd": round(sum(float(r["usd"]) for r in ok), 4), "billable_mb": round(sum(int(r["billable_bytes"] or 0) for r in ok) / 1e6, 1),
                "rows": len(sel), "failed_rows": len(sel) - len(ok)}
    summary = {root: {"contracts": total(root, "contracts"), "parent_upper_bound": total(root, "parent")} for root in ("GC", "MGC")}
    out = {"purpose": "Price the only unspent gold history under the existing Databento agreement; metadata only, nothing bought or delivered",
           "approval": APPROVAL, "dataset": DATASET, "dataset_range": rng, "dataset_range_error": err,
           "sessions": [FIRST_SESSION, LAST_SESSION], "never_overlaps_from": USED_FROM, "schemas": list(SCHEMAS), "endpoints": list(ALLOWED),
           "queried_at": datetime.now(timezone.utc).isoformat(), "summary": summary, "rows": rows}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "cost.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    (OUT / "cost.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")
    print(json.dumps({"dataset_range": rng, "summary": summary,
                      "errors": sorted({r["error"][:120] for r in rows if r["error"]})}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
