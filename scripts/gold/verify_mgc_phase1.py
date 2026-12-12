#!/usr/bin/env python3
"""Independent arithmetic check of MGC Phase 1. Reads saved ledgers only; reruns nothing.

    .venv/bin/python scripts/gold/verify_mgc_phase1.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.gold import specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_mgc_phase1_v1"
TICK, POINT, FEE = 0.1, 10.0, 1.92


def on_tick(x):
    return abs(x / TICK - round(x / TICK)) < 1e-6


def main() -> int:
    plan = w.read(OUT / "registration.json")
    results = w.read(OUT / "results.json")
    evaluation = set(pd.read_csv(ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_sessions_v2.csv").query("evaluation_eligible").session)
    rolls = set(plan["data_window"]["roll_sessions_excluded"])
    outcomes = {r["strategy_id"]: r for r in registry.read_registry() if r["event_type"] == "experiment_outcome"}
    failures, summary = [], []
    for card in results["cards"]:
        base = w.read(OUT / "runs" / card["id"] / "base.json")
        trades = base["trades"]
        net = 0.0
        for t in trades:
            d, q = t["direction"], t["quantity"]
            gross = d * (t["exit"] - t["entry"]) * POINT * q
            if abs(gross - t["gross_pnl"]) > 1e-6:
                failures.append((card["id"], t["entry_time"], "gross"))
            if abs(t["fees"] - FEE * q) > 1e-9 or abs(t["net_pnl"] - (gross - FEE * q)) > 1e-6:
                failures.append((card["id"], t["entry_time"], "net_or_fee"))
            if not all(on_tick(t[k]) for k in ("entry", "exit", "initial_stop", "target")):
                failures.append((card["id"], t["entry_time"], "off_tick"))
            if t["session"] not in evaluation or t["session"] in rolls or specs.partition_of(t["session"]) != "development":
                failures.append((card["id"], t["session"], "session_not_permitted"))
            if t["initial_risk_usd"] > 250 + 1e-6 or not 1 <= q <= 10:
                failures.append((card["id"], t["entry_time"], "risk_or_qty"))
            if not (t["entry_time"][:10] == t["session"] == t["exit_time"][:10]):
                failures.append((card["id"], t["entry_time"], "overnight"))
            net += t["net_pnl"]
        stats = card["statistics"]
        if abs(net - stats["net_usd"]) > 1e-6 or len(trades) != stats["trades"]:
            failures.append((card["id"], None, "totals"))
        contracts = sum(t["quantity"] for t in trades)
        stress = net - contracts * (2 * 1 * TICK * POINT + 0.58)
        if abs(stress - card["stress_same_fills"]["net_usd"]) > 1e-6:
            failures.append((card["id"], None, "stress"))
        rec = outcomes.get(card["id"])
        if rec is None or abs(rec["outcome"]["net_profit"] - net) > 1e-6 or rec["outcome"]["card_sha256"] != w.sha(OUT / "runs" / card["id"] / "card.json"):
            failures.append((card["id"], None, "registry_outcome"))
        summary.append({"id": card["id"], "trades": len(trades), "contracts": contracts, "net": round(net, 2), "stress": round(stress, 2),
                        "fills_by_rule": {k: v["fills"] for k, v in card["fill_rules"].items()}})
    report = {"configurations": len(results["cards"]), "failures": failures, "checked": summary, "verified": not failures}
    w.write(OUT / "verification.json", report)
    print(json.dumps({"configurations": report["configurations"], "trades": sum(s["trades"] for s in summary), "failures": failures[:10],
                      "verified": report["verified"]}, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
