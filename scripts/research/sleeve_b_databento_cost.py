"""Databento price quote for Sleeve B data sourcing (6E, 6J, 6B, ZN, CL, MCL): metadata only, nothing delivered or bought.

Owner 2026-12-03: "estimate actual pay-as-you-go dollar cost for 5-10 years on 1-2 roots first", while staying read-only
("do NOT purchase/download data, open any price bars, or register any trials yet").

    .venv/bin/python scripts/research/sleeve_b_databento_cost.py

- Calls only metadata.get_cost and metadata.get_billable_size. Both are free and return a number; neither delivers data.
- Every window ends at 2026-06-30T21:00Z (exclusive): 16:00 CT, when CME trade date 2026-06-30 closes. Trade date
  2026-07-01 opens at 17:00 CT on 30 June (22:00Z) and is sealed. The guard compares calendar dates only, so it is
  called with the last trade date as well.
- The first run (2026-12-03, 20:18Z) used end=2026-07-01, which is 00:00Z and so covers 18:00-20:00 ET on 30 June: the
  first two hours of sealed trade date 2026-07-01. Only window-wide cost and size totals came back, and no record was
  delivered. Its output file keeps that end_exclusive value.
- The key is read from .env and never printed.
- Writes reports/research/sleeve_b_data_v1/DATABENTO_COST_QUOTE.json (gitignored).
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

from c1_hist_databento import BASE, DATASET, key  # noqa: E402
from src.data_acquisition.protected import assert_permitted  # noqa: E402

ALLOWED = ("metadata.get_cost", "metadata.get_billable_size")
ROOTS = ("6E", "6J", "6B", "ZN", "CL", "MCL")
END = "2026-06-30T21:00:00Z"                          # exclusive: 16:00 CT, the close of trade date 2026-06-30
LAST_TRADE_DATE = date(2026, 6, 30)
SPANS = {"10y": "2016-07-01", "5y": "2021-07-01", "1y": "2025-07-01"}


def queries() -> list[tuple[str, str, str, str, str, str]]:
    """(root, symbol, stype_in, schema, span, start)."""
    q = []
    for root in ROOTS:
        for span in ("10y", "5y"):
            q.append((root, f"{root}.FUT", "parent", "ohlcv-1m", span, SPANS[span]))
            q.append((root, f"{root}.v.0", "continuous", "ohlcv-1m", span, SPANS[span]))
        q.append((root, f"{root}.FUT", "parent", "definition", "10y", SPANS["10y"]))
        q.append((root, f"{root}.FUT", "parent", "statistics", "10y", SPANS["10y"]))
    for root in ("CL", "ZN", "6E"):
        q.append((root, f"{root}.v.0", "continuous", "ohlcv-1s", "5y", SPANS["5y"]))
        q.append((root, f"{root}.v.0", "continuous", "tbbo", "1y", SPANS["1y"]))
    return q


def metadata(k: str, endpoint: str, symbol: str, stype: str, schema: str, start: str) -> float:
    if endpoint not in ALLOWED:
        raise SystemExit(f"refused: {endpoint} is not a free metadata endpoint")
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), timeout=120,
                             params={"dataset": DATASET, "symbols": symbol, "schema": schema, "start": start, "end": END,
                                     "stype_in": stype})
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return float(r.json())
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        raise SystemExit(f"{endpoint} failed for {symbol} {schema}: HTTP {r.status_code} {r.text[:200]}")
    raise SystemExit(f"{endpoint}: repeated failures")


def main() -> int:
    k = key()
    rows = []
    for root, sym, stype, schema, span, start in queries():
        assert_permitted(root, date.fromisoformat(start), LAST_TRADE_DATE)  # raises on any protected overlap
        usd = round(metadata(k, "metadata.get_cost", sym, stype, schema, start), 2)
        size = int(metadata(k, "metadata.get_billable_size", sym, stype, schema, start))
        rows.append({"root": root, "symbol": sym, "stype_in": stype, "schema": schema, "span": span, "start": start,
                     "end_exclusive": END, "usd": usd, "billable_bytes": size})
        print(f"{root:4s} {sym:9s} {schema:11s} {span:4s} ${usd:>9,.2f}  {size / 1e6:>10,.1f} MB", flush=True)
    out = ROOT / "reports/research/sleeve_b_data_v1/DATABENTO_COST_QUOTE.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"queried_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "dataset": DATASET,
                               "endpoints": list(ALLOWED), "note": "free metadata only; nothing delivered or bought",
                               "rows": rows}, indent=1))
    print(f"saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
