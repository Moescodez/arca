#!/usr/bin/env python3
"""Databento data for the C1 historical evidence package (owner approval 2026-11-10: "Approve package").

Two plans, each limited to what its registered test needs (docs/research/C1_HISTORICAL_EVIDENCE_PROPOSAL.md):
- B  (TF-MNQ-C1-INDEPENDENT-02): NQ quarterly outrights, ohlcv-1m + definition, sessions 2019-05-06..2022-10-21.
- A1 (TF-MNQ-C1-INDEPENDENT-01-A1): MNQ native quarterly contracts, ohlcv-1m + definition, 2023-11-01..2024-10-25
  (the frozen protocol's fixed window and contracts, as priced by scripts/mnq_c1_a1_databento_cost.py).

    .venv/bin/python scripts/research/c1_hist_databento.py cost        # metadata only (get_cost); nothing delivered
    .venv/bin/python scripts/research/c1_hist_databento.py fetch b     # needs B's registration and acquisition row
    .venv/bin/python scripts/research/c1_hist_databento.py fetch a1    # needs A1's registration and acquisition row

The approved purchase limit is $15 for both plans together. The key is read from .env and never printed. Raw files are
private research data (Databento terms §1.1, use ends at termination §9.3), kept under data/ and never uploaded.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from src.backtest.gold import registry_events as events  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

BASE = "https://hist.databento.com/v0"
DATASET = "GLBX.MDP3"
SCHEMAS = ("ohlcv-1m", "definition")
LIMIT_USD = 15.0
APPROVAL = ("Owner 2026-11-10 in Claude Code: 'Approve package', answering 'Approve the C1 historical evidence package "
            "(about $7-14 of Databento data)?' for the approval line in docs/research/C1_HISTORICAL_EVIDENCE_PROPOSAL.md: free "
            "Databento cost queries; purchases up to $15 in total; freezing and registering TF-MNQ-C1-INDEPENDENT-02 as "
            "designed; and running A1 as frozen with Databento as its L1 source, accepting that use ends if the account is "
            "terminated (§9.3)")
# Calendar-year chunks so a one-digit-year raw symbol always resolves to the intended contract. Every quarterly
# contract that the collector's roll rule can name as one of the two nearest active contracts is included.
PLANS = {
    "b": {"registration": "TF-MNQ-C1-INDEPENDENT-02-Q-R2-S1", "acquisition": "DATA-DATABENTO-NQ-C1-HIST-B-v1",
          "instrument": "NQ", "folder": "data/futures/c1_hist_b_v1/raw",
          "chunks": [("2019-05-01", "2020-01-01", ["NQM9", "NQU9", "NQZ9", "NQH0"]),
                     ("2020-01-01", "2021-01-01", ["NQH0", "NQM0", "NQU0", "NQZ0", "NQH1"]),
                     ("2021-01-01", "2022-01-01", ["NQH1", "NQM1", "NQU1", "NQZ1", "NQH2"]),
                     ("2022-01-01", "2022-10-22", ["NQH2", "NQM2", "NQU2", "NQZ2", "NQH3"])]},
    "a1": {"registration": "TF-MNQ-C1-INDEPENDENT-01-A1", "acquisition": "DATA-DATABENTO-MNQ-C1-A1-v1",
           "instrument": "MNQ", "folder": "data/futures/c1_a1_v1/raw",
           "chunks": [("2023-11-01", "2024-10-26", ["MNQZ3", "MNQH4", "MNQM4", "MNQU4", "MNQZ4"])]},
}


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("DATABENTO_API_KEY is not in .env")
    return k


def get_cost(k: str, symbols: list[str], schema: str, start: str, end: str) -> float:
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/metadata.get_cost", auth=(k, ""), timeout=120,
                             params={"dataset": DATASET, "symbols": ",".join(symbols), "schema": schema,
                                     "start": start, "end": end, "stype_in": "raw_symbol"})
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


def evidence_dir(plan: str) -> Path:
    return ROOT / ("reports/research/c1_hist_b_v1" if plan == "b" else "reports/research/c1_a1_run_v1")


def cost() -> int:
    k = key()
    out = {}
    for name, plan in PLANS.items():
        rows = [{"start": s, "end": e, "symbols": syms, "schema": sc, "usd": get_cost(k, syms, sc, s, e)}
                for s, e, syms in plan["chunks"] for sc in SCHEMAS]
        out[name] = {"rows": rows, "total_usd": round(sum(r["usd"] for r in rows), 4)}
    total = sum(v["total_usd"] for v in out.values())
    record = {"queried_at": datetime.now(timezone.utc).isoformat(), "endpoint": "metadata.get_cost", "dataset": DATASET,
              "plans": out, "total_usd": round(total, 4), "limit_usd": LIMIT_USD, "approval": APPROVAL}
    for name in PLANS:
        d = evidence_dir(name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "databento_cost.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps({n: v["total_usd"] for n, v in out.items()} | {"total_usd": round(total, 4), "limit_usd": LIMIT_USD}))
    return 0 if total <= LIMIT_USD else 3


def registered(name: str) -> bool:
    return any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == name for r in read_registry())


def fetch(plan_name: str) -> int:
    plan = PLANS[plan_name]
    if not registered(plan["registration"]):
        raise SystemExit(f"refused: {plan['registration']} is not registered; register before any data is fetched")
    cost_file = evidence_dir(plan_name) / "databento_cost.json"
    quoted = json.loads(cost_file.read_text())
    if quoted["total_usd"] > LIMIT_USD:
        raise SystemExit("refused: quoted total is above the approved $15")
    acq = events.record("dataset_acquisition_registration", plan["acquisition"],
                        {"instrument": plan["instrument"], "dataset": DATASET, "schemas": list(SCHEMAS),
                         "chunks": plan["chunks"], "quoted_usd": quoted["plans"][plan_name]["total_usd"],
                         "quoted_total_both_plans_usd": quoted["total_usd"], "limit_usd": LIMIT_USD,
                         "for": plan["registration"], "approval": APPROVAL,
                         "licence": "Databento terms on file: internal use (§1.1); use ends at termination (§9.3). Private; never uploaded"},
                        source="scripts/research/c1_hist_databento.py")
    k = key()
    folder = ROOT / plan["folder"]
    folder.mkdir(parents=True, exist_ok=True)
    for start, end, symbols in plan["chunks"]:
        for schema in SCHEMAS:
            target = folder / f"{schema}_{start}_{end}.csv"
            if target.exists():
                print(f"  exists: {target.name}")
                continue
            resp = requests.post(f"{BASE}/timeseries.get_range", auth=(k, ""), timeout=900, stream=True,
                                 data={"dataset": DATASET, "symbols": ",".join(symbols), "schema": schema, "start": start,
                                       "end": end, "stype_in": "raw_symbol", "encoding": "csv", "pretty_px": "true",
                                       "pretty_ts": "true", "map_symbols": "true"})
            if resp.status_code not in (200, 206):
                raise SystemExit(f"{schema} {start}: HTTP {resp.status_code}")
            h = hashlib.sha256()
            tmp = target.with_suffix(".part")
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(1 << 20):
                    fh.write(chunk)
                    h.update(chunk)
            tmp.rename(target)
            events.record("dataset_acquisition_receipt", f"{plan['acquisition']}-{schema}-{start}",
                          {"instrument": plan["instrument"], "acquisition": plan["acquisition"],
                           "acquisition_event_id": acq["event_id"], "schema": schema, "symbols": symbols, "start": start,
                           "end": end, "bytes": target.stat().st_size, "sha256": h.hexdigest(),
                           "http_status": resp.status_code, "x_warning": resp.headers.get("x-warning"),
                           "fetched_at": datetime.now(timezone.utc).isoformat()},
                          source="scripts/research/c1_hist_databento.py")
            print(f"  {schema} {start}..{end}: {target.stat().st_size:,} bytes, HTTP {resp.status_code}", flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["cost"]:
        raise SystemExit(cost())
    if sys.argv[1:2] == ["fetch"] and sys.argv[2:3] and sys.argv[2] in PLANS:
        raise SystemExit(fetch(sys.argv[2]))
    raise SystemExit("usage: cost | fetch b|a1")
