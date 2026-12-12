#!/usr/bin/env python3
"""MNQ-C1 A1 data pricing: Databento metadata ONLY (get_cost, get_billable_size). No market data is requested or delivered.

Owner decision 2026-11-07: "Lift pause, cost query" (lifts the 2026-11-04 data pause on TF-MNQ-C1-INDEPENDENT-01-A1 for a
free cost query only; nothing is bought). The window and instrument come from the frozen A1 PROTOCOL.json
(fixed_acquisition_start 2023-11-01, fixed_acquisition_end 2024-10-25, exact native MNQ quarterly contracts). The key is
read from .env and never printed. Output: reports/futures/trade_first/mnq_c1_independent_evaluation/a1_databento_cost_v1/.

    .venv/bin/python scripts/mnq_c1_a1_databento_cost.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://hist.databento.com/v0"
ALLOWED = ("metadata.get_cost", "metadata.get_billable_size")     # the only endpoints this script may call
DATASET = "GLBX.MDP3"
A1 = ROOT / "reports/futures/trade_first/mnq_c1_independent_evaluation/amended_a1"
OUT = ROOT / "reports/futures/trade_first/mnq_c1_independent_evaluation/a1_databento_cost_v1"
PROTOCOL_SHA = "e3f160edde4c18b8453ffd93d0ea9adc0ebcaa8e05c341bde9d0c0f99d136505"
# Quarterly contracts live in the window. The Z4 -> H5 roll falls in December 2024, after the fixed end, so H5 is not needed.
CONTRACTS = ["MNQZ3", "MNQH4", "MNQM4", "MNQU4", "MNQZ4"]
SCHEMAS = ["ohlcv-1m", "definition"]
START, END = "2023-11-01", "2024-10-26"          # UTC; Databento end is exclusive, so the fixed end date 2024-10-25 is included


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("⚠️ DATABENTO_API_KEY is not in .env")
    return k


def call(k: str, endpoint: str, params: dict) -> float:
    if endpoint not in ALLOWED:
        raise SystemExit(f"⚠️ refused: {endpoint} is not a metadata endpoint on the allow list")
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), timeout=120, params={"dataset": DATASET, **params})
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return float(r.json())
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        raise SystemExit(f"⚠️ {endpoint} failed: HTTP {r.status_code} {r.text[:200]}")
    raise SystemExit(f"⚠️ {endpoint}: repeated failures")


def main() -> int:
    protocol = json.loads((A1 / "PROTOCOL.json").read_text())
    if hashlib.sha256((A1 / "PROTOCOL.json").read_bytes()).hexdigest() != PROTOCOL_SHA:
        raise SystemExit("⚠️ A1 PROTOCOL.json hash mismatch: frozen protocol changed")
    data = protocol["unchanged_from_original"]["data_except_calendar"]
    if (data["fixed_acquisition_start"], data["fixed_acquisition_end"]) != ("2023-11-01", "2024-10-25"):
        raise SystemExit("⚠️ window differs from the frozen protocol")
    k = key()
    rows = []
    queries = [("raw_symbol", c) for c in CONTRACTS] + [("raw_symbol", ",".join(CONTRACTS)), ("parent", "MNQ.FUT")]
    for stype, symbols in queries:
        for schema in SCHEMAS:
            p = {"symbols": symbols, "schema": schema, "start": START, "end": END, "stype_in": stype}
            rows.append({"stype_in": stype, "symbols": symbols, "schema": schema, "start": START, "end": END,
                         "usd": call(k, "metadata.get_cost", p), "billable_bytes": call(k, "metadata.get_billable_size", p)})
            time.sleep(0.1)
    combined = [r for r in rows if r["symbols"] == ",".join(CONTRACTS)]
    summary = {"contracts_ohlcv_1m_plus_definition_usd": sum(r["usd"] for r in combined),
               "contracts_billable_bytes": sum(r["billable_bytes"] for r in combined),
               "parent_MNQ.FUT_ohlcv_1m_plus_definition_usd": sum(r["usd"] for r in rows if r["stype_in"] == "parent"),
               "per_contract_ohlcv_1m_usd": {r["symbols"]: r["usd"] for r in rows if r["symbols"] in CONTRACTS and r["schema"] == "ohlcv-1m"}}
    out = {"purpose": "Price A1's licensed-data option on Databento; metadata only, nothing purchased or delivered",
           "evaluation_id": protocol["evaluation_id"], "protocol_sha256": PROTOCOL_SHA, "dataset": DATASET,
           "window": [data["fixed_acquisition_start"], data["fixed_acquisition_end"]], "contracts": CONTRACTS, "schemas": SCHEMAS,
           "endpoints": list(ALLOWED), "queried_at": datetime.now(timezone.utc).isoformat(), "summary": summary, "rows": rows}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "cost.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    (OUT / "cost.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
