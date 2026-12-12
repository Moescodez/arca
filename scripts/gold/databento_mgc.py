#!/usr/bin/env python3
"""Databento MGC acquisition under GOLD-MGC-HIST-PARTITION-PLAN-v1. The API key is read from .env, never printed.

    .venv/bin/python scripts/gold/databento_mgc.py plan              # print the frozen plan (no network)
    .venv/bin/python scripts/gold/databento_mgc.py register-plan     # record the plan in the registry (no network)
    .venv/bin/python scripts/gold/databento_mgc.py cost              # metadata.get_cost only: no bars; writes cost.json
    .venv/bin/python scripts/gold/databento_mgc.py reconcile-fetch   # 2025-03-17..04-30 bars + definitions (already-used dates)
    .venv/bin/python scripts/gold/databento_mgc.py history-fetch     # refused until GOLD-G3-QUIET-SPEC-v1 is registered

Raw responses are stored privately under data/futures/gold_mgc_hist_v1/ with sha256 receipts; nothing is parsed into
prices here except by the admission and reconciliation steps.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from src.backtest.gold import hist_specs as hs, registry_events as events  # noqa: E402

BASE = "https://hist.databento.com/v0"
DATA = ROOT / "data/futures/gold_mgc_hist_v1"
EVID = ROOT / "reports/futures/claude_research/gold_mgc_hist_v1"
ACQ_NAME = "GOLD-MGC-HIST-ACQUISITION-v1"


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("⚠️ DATABENTO_API_KEY is not in .env. The owner adds it; it is never pasted into chat.")
    return k


def window_utc(a: str, b: str) -> tuple[str, str]:
    """Session dates a..b (inclusive) to [start, end) in UTC. A COMEX session runs 18:00 ET the day before to 17:00 ET:
    22:00Z..21:00Z in daylight time and 23:00Z..22:00Z in standard time. 22:00Z on the day before a and 22:00Z on b
    therefore bound exactly sessions a..b in both seasons (the 17:00-18:00 ET halt absorbs the hour)."""
    start = (date.fromisoformat(a) - timedelta(days=1)).isoformat() + "T22:00:00Z"
    end = date.fromisoformat(b).isoformat() + "T22:00:00Z"
    return start, end


def delivery(sym: str) -> tuple[int, int]:
    y = int(sym[-1])
    return (2010 + y if y >= 8 else 2020 + y), hs.MONTH_NUM[sym[3]]


def chunks() -> list[tuple[str, str, list[str]]]:
    """History in calendar-year pieces; each asks only for contracts delivering from that piece's start month to 14 months on."""
    a, b = hs.PARTITIONS["warm_up"][0], hs.PARTITIONS["validation"][1]
    out = []
    for y in range(int(a[:4]), int(b[:4]) + 1):
        lo, hi = max(a, f"{y}-01-01"), min(b, f"{y}-12-31")
        m0 = (int(lo[:4]), int(lo[5:7]))
        m1 = (int(hi[:4]) + (int(hi[5:7]) + 14 - 1) // 12, (int(hi[5:7]) + 14 - 1) % 12 + 1)
        syms = [c for c in hs.HISTORY_CONTRACTS if m0 <= delivery(c) <= m1]
        out.append((lo, hi, syms))
    return out


def requests_plan() -> list[dict]:
    r = hs.PARTITIONS["reconciliation"]
    pieces = [("reconciliation", r[0], r[1], hs.RECONCILIATION_CONTRACTS)] + [("history", lo, hi, syms) for lo, hi, syms in chunks()]
    out = []
    for purpose, a, b, syms in pieces:
        start, end = window_utc(a, b)
        for schema in hs.SCHEMAS:
            out.append({"purpose": purpose, "schema": schema, "symbols": syms, "sessions": [a, b], "start": start, "end": end})
    return out


def cost():
    k, rows = key(), []
    for q in requests_plan():
        resp = requests.get(f"{BASE}/metadata.get_cost", auth=(k, ""), timeout=60,
                            params={"dataset": hs.DATASET, "symbols": ",".join(q["symbols"]), "schema": q["schema"], "start": q["start"],
                                    "end": q["end"], "stype_in": "raw_symbol"})
        if resp.status_code != 200:
            raise SystemExit(f"⚠️ cost query failed for {q['purpose']} {q['schema']}: HTTP {resp.status_code} {resp.text[:200]}")
        rows.append({**{k_: v for k_, v in q.items() if k_ != "symbols"}, "symbols": q["symbols"], "usd": float(resp.json())})
    total = sum(r["usd"] for r in rows)
    out = {"plan": hs.NAME, "plan_sha256": hs.plan_sha256(), "queried_at": datetime.now(timezone.utc).isoformat(), "rows": rows, "total_usd": total,
           "note": "metadata.get_cost only; no bars requested"}
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "cost.json").write_text(json.dumps(out, indent=2) + "\n")
    for r in rows:
        print(f"  {r['purpose']:15s} {r['schema']:11s} {r['sessions'][0]}..{r['sessions'][1]} {len(r['symbols']):2d} symbols  ${r['usd']:.4f}")
    print(f"  total ${total:.4f} (credit $125). Nothing downloaded.")


def fetch(purpose: str):
    events.require("research_decision", hs.NAME)
    acq = events.require("dataset_acquisition_registration", ACQ_NAME)["payload"]
    k = key()
    for q in [x for x in requests_plan() if x["purpose"] == purpose]:
        hs.assert_request_allowed(q["sessions"][0], q["sessions"][1], purpose)
        target = DATA / "raw" / purpose / f"{q['schema']}_{q['sessions'][0]}_{q['sessions'][1]}.csv"
        if target.exists():
            print(f"  exists, not re-requested: {target.relative_to(ROOT)}")
            continue
        resp = requests.post(f"{BASE}/timeseries.get_range", auth=(k, ""), timeout=600, stream=True,
                             data={"dataset": hs.DATASET, "symbols": ",".join(q["symbols"]), "schema": q["schema"], "start": q["start"], "end": q["end"],
                                   "stype_in": "raw_symbol", "encoding": "csv", "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"})
        if resp.status_code != 200:
            raise SystemExit(f"⚠️ {purpose} {q['schema']} failed: HTTP {resp.status_code} {resp.text[:200]}")
        target.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        with target.open("wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
                h.update(chunk)
        receipt = {"purpose": purpose, "schema": q["schema"], "symbols": q["symbols"], "start": q["start"], "end": q["end"], "bytes": target.stat().st_size,
                   "sha256": h.hexdigest(), "fetched_at": datetime.now(timezone.utc).isoformat(), "acquisition": ACQ_NAME, "cost_estimate_usd": acq.get("total_usd")}
        events.record("dataset_acquisition_receipt", f"{ACQ_NAME}-{purpose}-{q['schema']}-{q['sessions'][0]}", {"instrument": "MGC", **receipt}, source="scripts/gold/databento_mgc.py")
        print(f"  ✅ {purpose} {q['schema']}: {receipt['bytes']:,} bytes, sha {receipt['sha256'][:12]}")


def register_acquisition():
    c = json.loads((EVID / "cost.json").read_text())
    if c["plan_sha256"] != hs.plan_sha256():
        raise SystemExit("⚠️ cost.json was made for a different plan")
    if c["total_usd"] >= 125:
        raise SystemExit("⚠️ Cost exceeds the $125 credit; the owner must approve before anything is fetched")
    events.record("dataset_acquisition_registration", ACQ_NAME,
                  {"instrument": "MGC", "plan": hs.NAME, "plan_sha256": hs.plan_sha256(), "requests": c["rows"], "total_usd": c["total_usd"],
                   "cost_queried_at": c["queried_at"], "paid_from": "Databento new-account credit (owner approved 2026-11-05)", "storage": "data/futures/gold_mgc_hist_v1 (private)"},
                  source="scripts/gold/databento_mgc.py")
    print(f"✅ Registered {ACQ_NAME} at ${c['total_usd']:.2f} estimated. Nothing downloaded.")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["plan", "register-plan", "cost", "register-acquisition", "reconcile-fetch", "history-fetch"])
    a = ap.parse_args()
    if a.step == "plan":
        print(json.dumps({**hs.PLAN, "plan_sha256": hs.plan_sha256(), "requests": [{**q, "symbols": len(q["symbols"])} for q in requests_plan()]}, indent=1))
    elif a.step == "register-plan":
        events.record("research_decision", hs.NAME, {"instrument": "MGC", **hs.PLAN, "plan_sha256": hs.plan_sha256()}, source="src/backtest/gold/hist_specs.py")
        print(f"✅ Registered {hs.NAME}. No network used.")
    elif a.step == "cost":
        cost()
    elif a.step == "register-acquisition":
        register_acquisition()
    elif a.step == "reconcile-fetch":
        fetch("reconciliation")
    else:
        fetch("history")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
