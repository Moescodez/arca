#!/usr/bin/env python3
"""GC 2018-2024 from Databento for the G3-QUIET GC-input structural audit (GOLD-GC-HIST-PARTITION-PLAN-v1).

    .venv/bin/python scripts/gold/databento_gc.py register   # proposal + plan (no network)
    .venv/bin/python scripts/gold/databento_gc.py cost       # metadata only; refuses above $12.83
    .venv/bin/python scripts/gold/databento_gc.py fetch      # yearly chunks, HTTP 200 or 206, warnings kept in receipts

Reuses databento_mgc's window and chunking functions by import (that file is not edited).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import requests  # noqa: E402

import databento_mgc as db  # noqa: E402
from src.backtest.gold import gc_hist as gh, registry_events as events  # noqa: E402

DATA = ROOT / "data/futures/gold_gc_hist_v1"
EVID = ROOT / "reports/futures/claude_research/gold_gc_hist_v1"
ACQ = "GOLD-GC-HIST-ACQUISITION-v1"


def requests_plan() -> list[dict]:
    out = []
    for q in [x for x in db.requests_plan() if x["purpose"] == "history"]:
        out.append({**q, "symbols": [s.replace("MGC", "GC", 1) for s in q["symbols"]]})
    return out


def register():
    events.record("research_decision", gh.PROPOSAL, gh.PROPOSAL_PAYLOAD, source="src/backtest/gold/gc_hist.py")
    events.record("research_decision", gh.NAME, {"instrument": "GC", **gh.PLAN, "plan_sha256": gh.plan_sha256()}, source="src/backtest/gold/gc_hist.py")
    print(f"✅ Registered {gh.PROPOSAL} and {gh.NAME}. No network used.")


def cost():
    k, rows = db.key(), []
    for q in requests_plan():
        r = requests.get(f"{db.BASE}/metadata.get_cost", auth=(k, ""), timeout=60,
                         params={"dataset": gh.DATASET, "symbols": ",".join(q["symbols"]), "schema": q["schema"], "start": q["start"], "end": q["end"], "stype_in": "raw_symbol"})
        if r.status_code != 200:
            raise SystemExit(f"⚠️ cost query HTTP {r.status_code}")
        rows.append({**q, "usd": float(r.json())})
    total = sum(r["usd"] for r in rows)
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "cost.json").write_text(json.dumps({"plan_sha256": gh.plan_sha256(), "rows": rows, "total_usd": total, "queried_at": datetime.now(timezone.utc).isoformat()}, indent=1) + "\n")
    print(f"GC total ${total:.4f} (limit ${gh.COST_LIMIT_USD}). Nothing downloaded.")
    if total > gh.COST_LIMIT_USD + 1e-9:
        raise SystemExit("⚠️ Above the approved limit; ask the owner before fetching")
    events.record("dataset_acquisition_registration", ACQ, {"instrument": "GC", "plan": gh.NAME, "plan_sha256": gh.plan_sha256(), "total_usd": total,
                                                             "limit_usd": gh.COST_LIMIT_USD, "paid_from": "existing Databento credit"}, source="scripts/gold/databento_gc.py")


def fetch():
    events.require("dataset_acquisition_registration", ACQ)
    k = db.key()
    for q in requests_plan():
        gh.assert_request_allowed(q["sessions"][0], q["sessions"][1])
        target = DATA / "raw" / f"{q['schema']}_{q['sessions'][0]}_{q['sessions'][1]}.csv"
        if target.exists():
            print(f"  exists: {target.name}")
            continue
        resp = requests.post(f"{db.BASE}/timeseries.get_range", auth=(k, ""), timeout=600, stream=True,
                             data={"dataset": gh.DATASET, "symbols": ",".join(q["symbols"]), "schema": q["schema"], "start": q["start"], "end": q["end"],
                                   "stype_in": "raw_symbol", "encoding": "csv", "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"})
        if resp.status_code not in (200, 206):
            raise SystemExit(f"⚠️ {q['schema']} {q['sessions']}: HTTP {resp.status_code}")
        target.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        with target.open("wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
                h.update(chunk)
        events.record("dataset_acquisition_receipt", f"{ACQ}-{q['schema']}-{q['sessions'][0]}",
                      {"instrument": "GC", "schema": q["schema"], "symbols": q["symbols"], "start": q["start"], "end": q["end"], "bytes": target.stat().st_size,
                       "sha256": h.hexdigest(), "http_status": resp.status_code, "x_warning": resp.headers.get("x-warning"),
                       "fetched_at": datetime.now(timezone.utc).isoformat()}, source="scripts/gold/databento_gc.py")
        print(f"  ✅ {q['schema']} {q['sessions'][0]}: {target.stat().st_size:,} bytes, HTTP {resp.status_code}", flush=True)


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    {"register": register, "cost": cost, "fetch": fetch}.get(step, lambda: (_ for _ in ()).throw(SystemExit("usage: register|cost|fetch")))()
