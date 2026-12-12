#!/usr/bin/env python3
"""LEVEL-DEPLETION protocol review item 6: exact Databento prices and availability. METADATA ONLY (metadata.get_cost and
metadata.get_dataset_range); nothing is purchased or delivered. The key is read from .env and never printed.
Writes docs/research/level_depletion/DATABENTO_COST_QUOTE.json.

    .venv/bin/python scripts/research/level_depletion_databento_cost.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/research"))
import requests  # noqa: E402
from c1_hist_databento import BASE, DATASET, get_cost, key  # noqa: E402  (reused helper, unchanged)

CODES = "HMUZ"


def quarterlies(root: str, year: int) -> list[str]:
    y, n = str(year)[-1], str(year + 1)[-1]
    return [f"{root}{c}{y}" for c in CODES] + [f"{root}H{n}"]


def gc_months(year: int) -> list[str]:          # GC active months G J M Q V Z, plus next G
    y, n = str(year)[-1], str(year + 1)[-1]
    return [f"GC{c}{y}" for c in "GJMQVZ"] + [f"GCG{n}"]


def plan():
    rows = []
    for y in range(2010, 2019):                  # NQ validation candidate 2010-06-06..2018-12-31
        rows.append(("NQ", quarterlies("NQ", y), f"{max(y, 2010)}-{'06-06' if y == 2010 else '01-01'}", f"{y + 1}-01-01"))
    for y in range(2010, 2018):                  # GC untouched candidate 2010-06-06..2018-06-30
        rows.append(("GC", gc_months(y), f"{y}-{'06-06' if y == 2010 else '01-01'}", f"{y + 1}-01-01"))
    rows.append(("GC", gc_months(2018), "2018-01-01", "2018-07-01"))
    return rows


def main():
    k = key()
    rng = requests.get(f"{BASE}/metadata.get_dataset_range", auth=(k, ""), params={"dataset": DATASET}, timeout=60)
    out = {"queried_at": datetime.now(timezone.utc).isoformat(), "dataset": DATASET, "endpoint": "metadata.get_cost",
           "dataset_range": rng.json() if rng.status_code == 200 else f"HTTP {rng.status_code}", "rows": []}
    for mkt, syms, s, e in plan():
        for schema in ("ohlcv-1m", "definition"):
            out["rows"].append({"market": mkt, "start": s, "end": e, "symbols": syms, "schema": schema,
                                "usd": round(get_cost(k, syms, schema, s, e), 6)})
    tot = {}
    for r in out["rows"]:
        tot[r["market"]] = round(tot.get(r["market"], 0) + r["usd"], 4)
    out["totals_usd"] = tot
    p = ROOT / "docs/research/level_depletion/DATABENTO_COST_QUOTE.json"
    p.write_text(json.dumps(out, indent=1))
    print(json.dumps({"dataset_range": out["dataset_range"], "totals_usd": tot,
                      "per_year": [(r["market"], r["start"][:4], r["usd"]) for r in out["rows"] if r["schema"] == "ohlcv-1m"]}, indent=1))


if __name__ == "__main__":
    main()
