"""Databento cost query for signed trade (order-flow) history: metadata only, nothing delivered or bought.

Owner approval 2026-11-25: "approve E1 and the Databento cost query".

    .venv/bin/python scripts/research/orderflow_databento_cost.py

- Calls only metadata.get_cost, which is free and returns a price.
- Every window is checked against the protected-window guard first, so a sealed period is never even priced.
- The key is read from .env and never printed.
- Writes reports/research/orderflow_cost_v1/COST_QUOTE.json.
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

# (label, instrument for the guard, symbol, stype_in, schema, start, end exclusive)
QUERIES = [
    ("MNQ front, trades, 2024-11..2026-01-02", "MNQ", "MNQ.v.0", "continuous", "trades", "2024-11-01", "2026-01-02"),
    ("MNQ front, mbp-1, 2024-11..2026-01-02", "MNQ", "MNQ.v.0", "continuous", "mbp-1", "2024-11-01", "2026-01-02"),
    ("MNQ all outrights, trades, 2024-11..2026-01-02", "MNQ", "MNQ.FUT", "parent", "trades", "2024-11-01", "2026-01-02"),
    ("NQ front, trades, 2019-05..2022-10", "NQ", "NQ.v.0", "continuous", "trades", "2019-05-01", "2022-10-22"),
    ("MGC front, trades, 2025-01..2026-06-29", "MGC", "MGC.v.0", "continuous", "trades", "2025-01-01", "2026-06-30"),
    ("MGC front, mbp-1, 2025-01..2026-06-29", "MGC", "MGC.v.0", "continuous", "mbp-1", "2025-01-01", "2026-06-30"),
    ("GC front, trades, 2020-06..2024-10", "GC", "GC.v.0", "continuous", "trades", "2020-06-01", "2024-11-01"),
]


def cost(k: str, symbol: str, stype: str, schema: str, start: str, end: str) -> float:
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/metadata.get_cost", auth=(k, ""), timeout=120,
                             params={"dataset": DATASET, "symbols": symbol, "schema": schema,
                                     "start": start, "end": end, "stype_in": stype})
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return float(r.json())
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        raise SystemExit(f"get_cost failed: HTTP {r.status_code} {r.text[:200]}")
    raise SystemExit("get_cost: repeated failures")


def main() -> int:
    k = key()
    rows = []
    for label, inst, sym, stype, schema, s, e in QUERIES:
        assert_permitted(inst, date.fromisoformat(s), date.fromisoformat(e))  # raises on any protected overlap
        usd = round(cost(k, sym, stype, schema, s, e), 2)
        rows.append({"label": label, "symbol": sym, "stype_in": stype, "schema": schema, "start": s, "end_exclusive": e, "usd": usd})
        print(f"{label:52s} ${usd:,.2f}")
    out = ROOT / "reports/research/orderflow_cost_v1/COST_QUOTE.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"queried_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "dataset": DATASET,
                               "endpoint": "metadata.get_cost (free; nothing delivered or bought)", "rows": rows}, indent=1))
    print(f"saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
