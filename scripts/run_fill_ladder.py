#!/usr/bin/env python3
"""Separate cost, order eligibility and fill probability on the registered MNQ 2R presets.

Each row uses identical signals, so a difference has one cause. These are execution
sensitivity runs, registered first, and select no strategy. No TradingView, provider or
broker access. Usage: OMP_NUM_THREADS=1 .venv/bin/python scripts/run_fill_ladder.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import replay_service as service  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/fill_ladder_v1"
PARTITION = "reused_development_20250317_20260102"
HYPOTHESIS = ("Cost, order eligibility and fill probability have separate effects on the same signals. "
              "Execution sensitivity only. It selects no strategy and changes no rule.")


def main():
    if OUT.exists():
        raise SystemExit(f"⚠️ {OUT} exists. Nothing was run.")
    study, changed = service.study()
    if changed:
        raise SystemExit("⚠️ Registered source changed: " + ", ".join(changed))
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    code = {"resting": w.sha(resting.__file__), "engine": w.sha(engine.__file__)}
    presets = [p["config"] for p in study["presets"] if p["config"]["exit"] == "2R"]
    OUT.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat()
    for c in presets:
        plan = hashlib.sha256(json.dumps({"ladder": c["id"], **code, "spec": spec}, sort_keys=True).encode()).hexdigest()
        registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=c["id"].replace("TF-CLAUDE-HTF-MNQ", "TF-LADDER-MNQ"), spec_sha256=spec, parameters={"plan_sha256": plan, "config": c, "rules": "7 order and cost rules"},
                                     instrument="MNQ", timeframe=f"{c['tf']}m entry", partition=PARTITION, status="REGISTERED_EXECUTION_SENSITIVITY", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {len(presets)} before opening price data")
    data, info = service.dataset()
    meta = execution.PRODUCTS["MNQ"]
    cards = []
    for c in presets:
        runs = resting.run_ladder(data, c, info)
        base = runs["resting_1_tick"]
        cards.append({"preset": c["id"], "family": c["family"], "tf": c["tf"],
                      "eligibility_and_fill_rule": {name: {k: v for k, v in reports.eligibility_row(name, r.trades, r.decisions).items() if k != "fills_on_sessions"} for name, r in runs.items()},
                      "cost_on_identical_resting_fills": [reports.same_fill_cost(base.trades, n, meta["tick"], meta["point"]) for n in (0, 1, 2, 4)],
                      "gap_risk": reports.gap_risk(base.trades), "gap_risk_market_entry": reports.gap_risk(runs["market_entry_1_tick"].trades), "statistics": reports.trade_statistics(base.trades, base.sessions),
                      "chains": {name: r.chain for name, r in runs.items()}})
        row = cards[-1]["eligibility_and_fill_rule"]
        print(f"📊 {c['family']} {c['tf']}m:", {n: (row[n]["fills"], round(row[n]["net_usd"], 2)) for n in row}, "same fills +2t", round(cards[-1]["cost_on_identical_resting_fills"][2]["net_usd"], 2), "over plan", cards[-1]["gap_risk"]["trades_over_plan"], "largest loss", round(cards[-1]["gap_risk"]["largest_realised_loss_usd"], 2))
    w.write(OUT / "ladder.json", {"cards": cards, "completed_at": datetime.now(timezone.utc).isoformat(), "code": code, "note": "Simulated development results. A fill-rule difference is selection, not cost."})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
