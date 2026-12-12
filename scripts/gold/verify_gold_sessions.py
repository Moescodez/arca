#!/usr/bin/env python3
"""Independent check of gold_sessions_v1 against the snapshot's own minutes. Reruns no strategy.

For every trade: entry = entry minute open + 1 adverse tick; the exit matches its minute (stop touched,
target traded through, gap open, or time-exit close - 1 tick); P&L and fees recompute; prices on tick;
planned risk within the frozen cap; session eligible and in development; exit before 16:55 ET.

    .venv/bin/python scripts/gold/verify_gold_sessions.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_sessions_v1"
TICK, POINT, FEE = 0.10, 10.0, 1.92


def close(a, b):
    return abs(a - b) < 1e-6


def main() -> int:
    plan = json.loads((OUT / "registration.json").read_text())
    results = json.loads((OUT / "results.json").read_text())
    frame = pd.read_csv(ROOT / plan["data"]["snapshot"])
    if hashlib.sha256((ROOT / plan["data"]["snapshot"]).read_bytes()).hexdigest() != plan["data"]["sha256"]:
        raise SystemExit("snapshot hash differs")
    frame["et"] = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
    bars = {(r.session, r.et.isoformat()): r for r in frame.itertuples()}
    excluded = set(plan["excluded_sessions"])
    outcomes = {r["strategy_id"]: r for r in registry.read_registry() if r["event_type"] == "experiment_outcome"}
    failures, checked = [], []
    for card in results["cards"]:
        res = json.loads((OUT / "runs" / card["id"] / "result.json").read_text())
        net_total = 0.0
        for t in res["trades"]:
            d, q, s = t["direction"], t["quantity"], t["session"]
            tag = (card["id"], t["entry_time"])
            e = bars.get((s, t["entry_time"]))
            if e is None or not close(t["entry"], round(e.open + d * TICK, 1)):
                failures.append(tag + ("entry_vs_minute",))
            x = bars.get((s, t["exit_time"]))
            if x is None:
                failures.append(tag + ("exit_minute_missing",))
            else:
                reason = t["exit_reason"]
                ok = {"STOP": (x.low <= t["initial_stop"] + 1e-9 if d == 1 else x.high >= t["initial_stop"] - 1e-9) and close(t["exit"], t["initial_stop"] - d * TICK),
                      "STOP_GAP": close(t["exit"], x.open) and d * (x.open - t["initial_stop"]) <= 1e-9,
                      "TARGET": (x.high >= t["target"] + TICK - 1e-9 if d == 1 else x.low <= t["target"] - TICK + 1e-9) and close(t["exit"], t["target"]),
                      "TIME_EXIT": close(t["exit"], round(x.close - d * TICK, 1)),
                      "FLAT_1655": close(t["exit"], round(x.close - d * TICK, 1))}.get(reason, False)
                if not ok:
                    failures.append(tag + ("exit_vs_minute:" + reason,))
            gross = d * (t["exit"] - t["entry"]) * POINT * q
            if not close(gross, t["gross_pnl"]) or not close(t["net_pnl"], gross - FEE * q) or not close(t["fees"], FEE * q):
                failures.append(tag + ("pnl",))
            if any(abs(t[k] / TICK - round(t[k] / TICK)) > 1e-6 for k in ("entry", "exit", "initial_stop", "target")):
                failures.append(tag + ("off_tick",))
            if t["planned_risk_usd"] > 250 + 1e-6 or not 1 <= q <= 10:
                failures.append(tag + ("planned_risk_or_qty",))
            if s in excluded or specs.partition_of(s) != "development":
                failures.append(tag + ("session",))
            if t["exit_time"][11:16] > "16:54" or t["exit_time"] < t["entry_time"]:
                failures.append(tag + ("exit_time",))
            net_total += t["net_pnl"]
        if not close(net_total, card["statistics"]["net_usd"]) or len(res["trades"]) != card["statistics"]["trades"]:
            failures.append((card["id"], None, "totals"))
        rec = outcomes.get(card["id"])
        card_sha = hashlib.sha256((OUT / "runs" / card["id"] / "card.json").read_bytes()).hexdigest()
        if rec is None or not close(rec["outcome"]["net_profit"], net_total) or rec["outcome"]["card_sha256"] != card_sha:
            failures.append((card["id"], None, "registry_outcome"))
        checked.append({"id": card["id"], "trades": len(res["trades"]), "net": round(net_total, 2)})
    report = {"verified": not failures, "failures": failures, "checked": checked}
    (OUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"verified": report["verified"], "trades": sum(c["trades"] for c in checked), "failures": failures[:12]}, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
