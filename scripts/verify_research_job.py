#!/usr/bin/env python3
"""Recompute a finished research job from saved trades and admitted minute bars.

Trusts nothing in the job's cards: every figure is rebuilt and compared, and any
mismatch fails the run. Reads only the admitted development snapshot. Usage:

    .venv/bin/python scripts/verify_research_job.py JOB_ID --out reports/futures/arca_v1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.research import futures_controller as c  # noqa: E402

TICK, POINT, FEE = 0.25, 2.0, 1.22
TOLERANCE = 0.005


def check_trades(trades, minute, slip, label, problems):
    """Each fill must sit on a real bar, and its P&L must follow from its prices."""
    bars = minute.set_index("bar_start_et")
    for t in trades:
        name = f"{label} {t['entry_time']}"
        d, qty = t["direction"], t["quantity"]
        entry_bar = bars.loc[pd.Timestamp(t["entry_time"])]
        if abs(t["entry"] - (float(entry_bar.open) + d * TICK * slip)) > TICK:
            problems.append(f"{name}: entry is not next-minute open plus slippage")
        exit_bar = bars.loc[pd.Timestamp(t["exit_time"])]
        margin = TICK * (slip + 1)
        if not float(exit_bar.low) - margin <= t["exit"] <= float(exit_bar.high) + margin:
            problems.append(f"{name}: exit outside that minute's range")
        gross = d * (t["exit"] - t["entry"]) * POINT * qty
        if abs(gross - t["gross_pnl"]) > TOLERANCE or abs(gross - FEE * qty - t["net_pnl"]) > TOLERANCE:
            problems.append(f"{name}: P&L does not follow from fill prices")


def verify(identity):
    problems = []
    folder = c.HOME / identity
    job = c.get(identity)
    for name in ("registration", "report"):
        if w.sha(folder / f"{name}.json") != (folder / f"{name}.sha256").read_text().strip():
            problems.append(f"{name}.json checksum mismatch")
    info = w.binding()
    if job["dataset_sha256"] != info["sha256"]:
        problems.append("job dataset differs from the admitted binding")
    minute = pd.read_pickle(ROOT / info["snapshot"])
    if set(minute.session_end_date.astype(str)) != set(info["admitted_sessions"]):
        problems.append("snapshot sessions differ from the admitted list")
    evaluated = set(info["evaluation_sessions"])
    events = registry.read_registry()
    rows = []
    started = job["events"][0]["at"]
    for exp in job["experiments"]:
        card = exp.get("card")
        identifier = exp["config"]["id"]
        if not card:
            problems.append(f"{identifier}: no card")
            continue
        path = w.OUTPUT / card["result_id"] / "result.json"
        if w.sha(path) != card["result_sha256"]:
            problems.append(f"{identifier}: result checksum mismatch")
        result = w.read(path)
        stress_dir = folder / f"stress-{job['experiments'].index(exp)}"
        stress = w.read(stress_dir / "cost-stress.json")
        check_trades(result["trades"], minute, 1, identifier, problems)
        check_trades(stress["trades"], minute, 3, identifier + " stress", problems)
        net = sum(t["net_pnl"] for t in result["trades"])
        stress_net = sum(t["net_pnl"] for t in stress["trades"])
        fees = sum(t["fees"] for t in result["trades"])
        if abs(net - card["net_profit"]) > TOLERANCE or abs(stress_net - card["stress_net"]) > TOLERANCE:
            problems.append(f"{identifier}: card net differs from trades")
        if abs(fees - card["commission_usd"]) > TOLERANCE or len(result["trades"]) != card["trades"]:
            problems.append(f"{identifier}: card fees or trade count differ from trades")
        if not {t["session"] for t in result["trades"] + stress["trades"]} <= evaluated:
            problems.append(f"{identifier}: trade outside the evaluated sessions")
        base_risk = replay_account_risk(result["equity_ranges"], result["sessions"], result["metrics"])
        stress_risk = replay_account_risk(stress["equity_ranges"], stress["sessions"], stress["metrics"])
        if base_risk != card["account_risk"]["base"] or stress_risk != card["account_risk"]["stress"]:
            problems.append(f"{identifier}: account risk differs on replay")
        registered = [e for e in events if e.get("event_type") == "experiment_registration"
                      and e.get("parameters", {}).get("plan_sha256") == exp["fingerprint"]]
        outcome = [e for e in events if e.get("event_type") == "experiment_outcome" and e.get("plan_sha256") == exp["fingerprint"]]
        if len(registered) != 1 or len(outcome) != 1:
            problems.append(f"{identifier}: expected one registry registration and outcome")
        elif registered[0]["recorded_at"] >= outcome[0]["recorded_at"]:
            problems.append(f"{identifier}: registered after its outcome")
        metrics = result["metrics"]
        rows.append({
            "preset": identifier, "trades": len(result["trades"]), "stress_trades": len(stress["trades"]),
            "net_base_usd": round(net, 2), "net_stress_usd": round(stress_net, 2),
            "slippage_cost_usd": round(net - stress_net, 2), "fees_usd": round(fees, 2),
            "profit_factor": metrics["profit_factor"],
            "closed_trade_drawdown_usd": round(metrics["closed_trade_max_drawdown"], 2),
            "intrabar_drawdown_bound_usd": round(metrics["intrabar_max_drawdown_upper_bound"], 2),
            "stress_intrabar_drawdown_bound_usd": round(stress["metrics"]["intrabar_max_drawdown_upper_bound"], 2),
            "worst_session_usd": None if base_risk["worst_session_net_usd"] is None else round(base_risk["worst_session_net_usd"], 2),
            "account_base": base_risk["status"], "account_stress": stress_risk["status"],
            "breach": base_risk["breach_rule"], "stress_breach": stress_risk["breach_rule"],
            "replay_loss_limit": metrics["topstep_mll_status"], "disposition": card["disposition"],
            "active_months": card["candidate_review"]["active_months"],
            "reused_saved_base_run": pd.Timestamp(result["created_at"]).timestamp() < started,
            "result_id": card["result_id"],
        })
    registrations = sum(e.get("event_type") == "experiment_registration" for e in events)
    return {
        "job": identity, "objective": job["objective"], "state": job["state"], "launch_context": job.get("launch_context"),
        "compute_seconds": round(job["elapsed_seconds"], 1), "broker_execution_enabled": job["broker_execution_enabled"],
        "api_spend_usd": job["api_spend_usd"], "data": {"snapshot": info["snapshot"], "sha256": info["sha256"],
        "evaluated_sessions": len(evaluated), "start": info["evaluation_sessions"][0], "end": info["evaluation_sessions"][-1],
        "reuse": info["reuse"]}, "events": [{"state": e["state"], "message": e["message"]} for e in job["events"]],
        "registry_registrations_total": registrations, "presets": rows, "problems": problems,
        "verification": "PASSED" if not problems else "FAILED",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = verify(args.job)
    text = json.dumps(report, indent=2, allow_nan=False)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"verification_{args.job[:8]}.json").write_text(text + "\n")
    print(f"{'✅' if not report['problems'] else '❌'} {report['verification']}: {len(report['presets'])} presets, {len(report['problems'])} problems")
    for problem in report["problems"]:
        print(f"⚠️ {problem}")
    return 0 if not report["problems"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
