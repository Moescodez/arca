#!/usr/bin/env python3
"""Explain the four MNQ-C1 N1 trades from saved evidence only: Arca's licensed minute bars and ledgers, and the
owner-imported TradingView exports already stored by the packet workflow. No backtest, no new trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/reconcile_n1_trades.py
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.research import tradingview_packet as packets  # noqa: E402
from src.research.native_execution_model import pine_port_exit  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/native_n1_reconciliation_v1"
PACKET = "mnq_c1_native_dev_v1"
BINDING = ROOT / "reports/futures/trade_first/micro_extension_v1/DATA_BINDINGS.json"


def native_trades(run: dict) -> list[dict]:
    path = packets.RESULTS / PACKET / "exports" / f"{run['export_sha256'][:16]}_{run['export_file']}"
    return packets._native_trades(path.read_text())


def drawdown(nets: list[float]) -> float:
    peak = equity = worst = 0.0
    for net in nets:
        equity += net
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return round(worst, 2)


def main() -> None:
    info = json.loads(BINDING.read_text())["MNQ"]
    minute = pd.read_pickle(ROOT / info["snapshot"])
    minute["day"] = minute.session_end_date.astype(str)
    minute["hm"] = minute.bar_start_et.dt.strftime("%H:%M")
    built = packets.packet(PACKET)
    results = packets.results(PACKET)
    cases, impact = [], {}
    for comparison in results["comparison"]:
        run, scenario, index = comparison["native"], comparison["scenario"], comparison["segment"]
        ledger = built["_rows"][scenario][index]
        native = native_trades(run)
        slip = built["spec"]["scenarios"][scenario]["slippage"]
        for diff in run["trade_comparison"]["differences"]:
            a, n = ledger[diff["trade"] - 1], native[diff["trade"] - 1]
            day, entry_hm = a["session"], a["entry_time"][11:16]
            path = minute[(minute.day == day) & (minute.hm >= entry_hm)].sort_values("bar_start_et")
            bars = [{"time": r.hm, "open": float(r.open), "high": float(r.high), "low": float(r.low)} for r in path.itertuples()]
            d = int(a["direction"])
            model = pine_port_exit(bars, d, float(a["initial_stop"]), float(a["target"]), slip)
            through = (bars[0]["low"] <= float(a["target"]) - .25) if d == -1 else (bars[0]["high"] >= float(a["target"]) + .25)
            stop_in_entry_minute = (bars[0]["high"] >= float(a["initial_stop"])) if d == -1 else (bars[0]["low"] <= float(a["initial_stop"]))
            reached_by = round(abs((bars[0]["low"] if d == -1 else bars[0]["high"]) - float(a["target"])) / .25)
            cases.append({"scenario": scenario, "symbol": comparison["symbol"], "trade": diff["trade"], "session": day, "side": "short" if d == -1 else "long",
                          "signal_time": a["signal_time"][11:16], "entry_minute": bars[0], "entry": float(a["entry"]), "stop": float(a["initial_stop"]), "target": float(a["target"]),
                          "target_traded_through_in_entry_minute": through, "ticks_beyond_target": reached_by, "stop_touched_in_entry_minute": stop_in_entry_minute,
                          "arca_exit": {"time": a["exit_time"][11:16], "price": float(a["exit"]), "reason": a["exit_reason"], "net": float(a["net_pnl"])},
                          "native_exit": {"time": n["exit_time"][11:16], "price": n["exit"], "reason": n["reason"], "net": n["net"]},
                          "model_exit": model, "model_reproduces_native": model["time"] == n["exit_time"][11:16] and abs(model["price"] - n["exit"]) < 1e-9 and model["reason"] == n["reason"],
                          "path_after_entry": bars[1:6]})
        arca_nets = [float(t["net_pnl"]) for t in ledger]
        native_nets = [t["net"] for t in native]
        row = impact.setdefault(scenario, {"arca": [], "native": []})
        row["arca"] += arca_nets
        row["native"] += native_nets
    summary = {s: {"net_arca": round(sum(v["arca"]), 2), "net_native": round(sum(v["native"]), 2), "closed_drawdown_arca": drawdown(v["arca"]),
                   "closed_drawdown_native": drawdown(v["native"]), "wins_arca": sum(x > 0 for x in v["arca"]), "wins_native": sum(x > 0 for x in v["native"])}
               for s, v in impact.items()}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "n1_trades.json").write_text(json.dumps({"cases": cases, "impact": summary}, indent=2))
    for c in cases:
        print(c["scenario"], c["symbol"].split(":")[1], f"#{c['trade']}", c["session"], c["side"], "entry", c["entry"], "stop", c["stop"], "target", c["target"],
              "| entry minute", c["entry_minute"], "through by", c["ticks_beyond_target"], "ticks | stop touched", c["stop_touched_in_entry_minute"],
              "| Arca", c["arca_exit"], "| native", c["native_exit"], "| model reproduces native:", c["model_reproduces_native"])
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
