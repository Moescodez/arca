#!/usr/bin/env python3
"""Compare a resting-limit version with saved TradingView trades, trade by trade.

Runs the six registered MNQ 2R presets once, registered first, and joins each trade to
its saved native export. Reads native evidence only: no TradingView run, no provider
call. Native results stay potentially contaminated and cannot support promotion. Usage:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/reconcile_native_trades.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/reconcile_native_trades.py
"""
from __future__ import annotations

import argparse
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
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

VERSIONS = {"v1": resting.RestingLimitEngine, "v2": resting.RestingLimitV2Engine}
FOLDERS = {"v1": "native_reconciliation_v1", "v2": "native_reconciliation_v2"}
OUT = None  # Set from --version.
ENGINE = None
PARTITION = "reused_development_20250317_20260102"
HYPOTHESIS = ("Resting-limit execution, which the registered specification describes, reproduces saved native 2R entries "
              "more closely than IOC. This tests order semantics, not profitability, and no rule is changed on the result.")


def plan():
    study, changed = service.study()
    if changed:
        raise SystemExit("⚠️ Registered source changed: " + ", ".join(changed))
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    code = w.sha(resting.__file__)
    rows = []
    for preset in study["presets"]:
        config = preset["config"]
        if config["exit"] != "2R":
            continue
        run_id = config["id"].replace("TF-CLAUDE-HTF-MNQ", "TF-RECON-MNQ").replace("-v2", f"-{ENGINE.model.replace('replay_', '').replace('_', '-')}")
        rows.append({"config": {**config, "id": run_id}, "source_preset": config["id"],
                     "plan_sha256": hashlib.sha256(json.dumps({"id": run_id, "model": ENGINE.model, "engine": code, "base": w.sha(engine.__file__), "spec": spec}, sort_keys=True).encode()).hexdigest()})
    return {"model": ENGINE.model, "spec_sha256": spec, "presets": rows, "resting_sha256": code, "base_engine_sha256": w.sha(engine.__file__), "hypothesis": HYPOTHESIS, "partition": PARTITION,
            "routing": {"native": "Saved exports only. No TradingView run.", "external": "Admitted MNQ development snapshot.", "unsupported": "Native tick path, native roll dates, real fills."}, "broker_execution_enabled": False}


def register(p):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {x["plan_sha256"] for x in p["presets"]} & known or OUT.exists():
        raise SystemExit(f"⚠️ Already registered or {OUT} exists. Nothing was run.")
    w.write(OUT / "registration.json", p)
    now = datetime.now(timezone.utc).isoformat()
    for row in p["presets"]:
        c = row["config"]
        registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=c["id"], spec_sha256=p["spec_sha256"], parameters={"plan_sha256": row["plan_sha256"], "config": c, "execution_model": p["model"]},
                                     instrument="MNQ", timeframe=f"{c['tf']}m entry, 15m structure, 1h trend", partition=PARTITION, status="REGISTERED_EXECUTION_RECONCILIATION", timestamp=now, source=str(OUT.relative_to(ROOT)))


def native_trades(family, tf, exit_rule):
    rows = w.read(w.NATIVE / "NATIVE_VERIFICATION.json")
    return next(r for r in rows if r["file"] == f"{family}_{tf}_{exit_rule}_1tick.xlsx")


def session_of(iso):
    return iso[:10]


def join(local, native):
    """One row per session and side. Native bar labels are the bar's open, as a fill at that open would be."""
    rows = []
    used = set()
    for n in native:
        side = 1 if n["side"] == "long" else -1
        match = next((i for i, t in enumerate(local) if i not in used and t["session"] == session_of(n["entry"]) and t["direction"] == side), None)
        if match is None:
            rows.append({"status": "NATIVE_ONLY", "session": session_of(n["entry"]), "side": n["side"], "native_entry_time": n["entry"], "native_entry": n["entry_price"], "native_net": n["net_usd"], "native_exit_reason": n["exit_reason"]})
            continue
        used.add(match)
        t = local[match]
        minutes = (datetime.fromisoformat(t["entry_time"][:19]) - datetime.fromisoformat(n["entry"][:19])).total_seconds() / 60
        rows.append({"status": "MATCHED", "session": t["session"], "side": n["side"], "native_entry_time": n["entry"], "local_entry_time": t["entry_time"][:19], "entry_minutes_apart": minutes,
                     "native_entry": n["entry_price"], "local_entry": t["entry"], "entry_points_apart": t["entry"] - n["entry_price"], "native_exit": n["exit_price"], "local_exit": t["exit"],
                     "native_exit_reason": n["exit_reason"], "local_exit_reason": t["exit_reason"], "native_net": n["net_usd"], "local_net": t["net_pnl"], "net_apart": t["net_pnl"] - n["net_usd"], "fill_kind": t.get("fill_kind")})
    for i, t in enumerate(local):
        if i not in used:
            rows.append({"status": "LOCAL_ONLY", "session": t["session"], "side": "long" if t["direction"] == 1 else "short", "local_entry_time": t["entry_time"][:19], "local_entry": t["entry"], "local_net": t["net_pnl"], "local_exit_reason": t["exit_reason"], "fill_kind": t.get("fill_kind")})
    return sorted(rows, key=lambda r: r["session"])


def explain_session(config, day, data, info):
    """Every rule check and decision on one session, as the clock saw it."""
    run = ENGINE(data, config, info)
    run.advance_to_session(day)
    run.retain_events = True
    run.step(data.session_start.get(day) + 390 - run.cursor)
    keep = ("RULE_EVAL", "SIGNAL", "DECISION", "ORDER_SUBMITTED", "ORDER_FILLED", "ORDER_EXPIRED", "POSITION_EXIT", "EXECUTION_UNCERTAIN")
    return [{k: v for k, v in e.items() if k not in ("bar_start_utc", "bar_end_utc", "hour_source_end_utc", "structure_source_end_utc", "seq")} for e in run.events if e["type"] in keep]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--version", choices=sorted(VERSIONS), default="v2")
    args = parser.parse_args()
    global OUT, ENGINE
    OUT, ENGINE = ROOT / "reports/futures/claude_research" / FOLDERS[args.version], VERSIONS[args.version]
    p = plan()
    if args.plan:
        print(f"🎯 {len(p['presets'])} presets planned, nothing registered: {[x['config']['id'] for x in p['presets']]}")
        return 0
    register(p)
    print(f"✅ Registered {len(p['presets'])} before opening price data")
    data, info = service.dataset()
    results, rows_all = [], {}
    for row in p["presets"]:
        c = row["config"]
        run = ENGINE(data, c, info).run()
        ioc = w.read(service.STUDY / "runs" / row["source_preset"] / "base.json")
        native = native_trades(c["family"], c["tf"], c["exit"])
        rows = join(run.trades, native["trades"])
        ioc_rows = join(ioc["trades"], native["trades"])
        rows_all[c["id"]] = rows
        count = lambda rs, s: sum(r["status"] == s for r in rs)
        same_time = sum(r["status"] == "MATCHED" and r["entry_minutes_apart"] == 0 for r in rows)
        same_time_ioc = sum(r["status"] == "MATCHED" and r["entry_minutes_apart"] == 0 for r in ioc_rows)
        stats = reports.trade_statistics(run.trades, run.sessions)
        card = {"id": c["id"], "family": c["family"], "tf": c["tf"], "native_trades": len(native["trades"]), "native_net_usd": native["verified_net_usd"], "local_trades": len(run.trades), "local_net_usd": stats["net_usd"],
                "matched": count(rows, "MATCHED"), "same_entry_time": same_time, "native_only": count(rows, "NATIVE_ONLY"), "local_only": count(rows, "LOCAL_ONLY"), "net_apart_on_matched_usd": sum(r.get("net_apart", 0) for r in rows),
                "ioc_trades": len(ioc["trades"]), "ioc_net_usd": ioc["metrics"]["net_profit"], "ioc_matched": count(ioc_rows, "MATCHED"), "ioc_same_entry_time": same_time_ioc, "uncertainty_flags": sum(len(t["uncertainty"]) for t in run.trades), "chain": run.chain}
        w.write(OUT / "runs" / c["id"] / "base.json", run.result())
        w.write(OUT / "runs" / c["id"] / "joined.json", rows)
        results.append(card)
        registry.record_experiment_outcome(strategy_id=c["id"], plan_sha256=row["plan_sha256"], status="EXECUTION_RECONCILIATION_RESULT",
                                           outcome={"net_profit": stats["net_usd"], "trades": stats["trades"], "matched": card["matched"], "same_entry_time": same_time, "native_trades": card["native_trades"]},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
        print(f"📊 {c['id']}: {stats['trades']} trades, net {stats['net_usd']:.2f}. Native {card['native_trades']}, net {card['native_net_usd']:.2f}. Matched {card['matched']}, same time {same_time}, native only {card['native_only']}, local only {card['local_only']}. IOC matched {card['ioc_matched']}, same time {same_time_ioc}")
    unexplained = {}
    for preset, rows in rows_all.items():
        for r in rows:
            if r["status"] != "MATCHED" or r["entry_minutes_apart"] != 0:
                unexplained.setdefault(r["session"], []).append({"preset": preset, **r})
    sessions = {}
    configs = {x["config"]["id"]: x["config"] for x in p["presets"]}
    for day, items in sorted(unexplained.items()):
        if day in data.session_start:
            sessions[day] = {"rows": items, "local_events": {i["preset"]: explain_session(configs[i["preset"]], day, data, info) for i in items}}
    w.write(OUT / "reconciliation.json", {"cards": results, "unmatched_sessions": sessions, "totals": {k: sum(c[k] for c in results) for k in ("native_trades", "local_trades", "matched", "same_entry_time", "native_only", "local_only", "ioc_matched", "ioc_same_entry_time")}, "completed_at": datetime.now(timezone.utc).isoformat()})
    print("✅", {k: sum(c[k] for c in results) for k in ("native_trades", "local_trades", "matched", "same_entry_time", "native_only", "local_only", "ioc_matched", "ioc_same_entry_time")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
