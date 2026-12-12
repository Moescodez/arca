#!/usr/bin/env python3
"""Independent check of G1 Stage A from the snapshot's own minutes and the saved outcome table. Reruns nothing.

Checks every one of the 1,909 cells against its minutes (entry = minute open + 1 tick at the first minute at or
after the signal end; exit consistent with stop, gap, target or 08:15 time exit; P&L and fee), that the G1
column equals the saved G1 ledger, then redraws the seeded replications and recomputes p and percentile.

    .venv/bin/python scripts/gold/verify_g1_stage_a.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_g1_stage_a_v1"
TICK, POINT, FEE = 0.10, 10.0, 1.92


def close(a, b):
    return abs(a - b) < 1e-6


def main() -> int:
    plan = json.loads((OUT / "registration.json").read_text())
    res = json.loads((OUT / "results.json").read_text())
    cells = json.loads((OUT / "outcome_table.json").read_text())["cells"]
    adm = json.loads((ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_v3.json").read_text())
    f = pd.read_csv(ROOT / adm["snapshot"])
    f["et"] = pd.to_datetime(f.ts_ns, utc=True).dt.tz_convert("America/New_York")
    by = {s: g.reset_index(drop=True) for s, g in f.groupby("session")}
    fails = []
    for c in cells:
        g = by[c["session"]]
        sig = pd.Timestamp(c["signal_end"])
        first = g[g.et >= sig].iloc[0]
        d, q = c["direction"], c["quantity"]
        if first.et.isoformat() != c["entry_time"] or not close(c["entry"], round(first.open + d * TICK, 1)):
            fails.append((c["session"], c["candidate"], "entry")); continue
        x = g[g.et.map(lambda v: v.isoformat()) == c["exit_time"]]
        if x.empty:
            fails.append((c["session"], c["candidate"], "exit_minute")); continue
        x = x.iloc[0]
        ok = {"STOP": (x.low <= c["stop"] + 1e-9 if d == 1 else x.high >= c["stop"] - 1e-9) and close(c["exit"], c["stop"] - d * TICK),
              "STOP_GAP": close(c["exit"], x.open) and d * (x.open - c["stop"]) <= 1e-9,
              "TARGET": (x.high >= c["target"] + TICK - 1e-9 if d == 1 else x.low <= c["target"] - TICK + 1e-9) and close(c["exit"], c["target"]),
              "TIME_EXIT": close(c["exit"], round(x.close - d * TICK, 1)) and x.et.strftime("%H:%M") == "08:14"}.get(c["reason"], False)
        if not ok:
            fails.append((c["session"], c["candidate"], "exit:" + c["reason"]))
        if not close(c["net"], d * (c["exit"] - c["entry"]) * POINT * q - FEE * q) or not close(abs(c["entry"] - c["stop"]), c["stop_distance"]):
            fails.append((c["session"], c["candidate"], "pnl_or_stop"))
    sessions = list(dict.fromkeys(c["session"] for c in cells))
    table = np.array([[c["net"] for c in cells if c["session"] == s] for s in sessions])
    g1 = json.loads((ROOT / "reports/futures/claude_research/gold_sessions_v1/runs/TF-GOLD-SESSION-G1-v1/result.json").read_text())["trades"]
    for t in g1:
        own = [c for c in cells if c["session"] == t["session"] and c["signal_end"] == pd.Timestamp(t["signal_time"]).isoformat()]
        if len(own) != 1 or not close(own[0]["net"], t["net_pnl"]):
            fails.append((t["session"], None, "g1_cell"))
    draws = np.random.default_rng(plan["seed"]).integers(0, 23, size=(plan["replications"], len(sessions)))
    totals = table[np.arange(len(sessions)), draws].sum(axis=1)
    g1_total = sum(t["net_pnl"] for t in g1)
    p = (1 + int((totals >= g1_total - 1e-9).sum())) / (1 + plan["replications"])
    if not close(p, res["p_value_one_sided"]) or not np.allclose(totals, np.load(OUT / "replication_totals.npy")):
        fails.append((None, None, "replications"))
    out = next(r for r in registry.read_registry() if r["event_type"] == "experiment_outcome" and r.get("strategy_id") == plan["trial"])
    if out["outcome"]["classification"] != res["classification"]:
        fails.append((None, None, "registry"))
    report = {"verified": not fails, "cells_checked": len(cells), "g1_cells_matched": len(g1), "p_recomputed": p, "failures": fails[:20]}
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=1))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
