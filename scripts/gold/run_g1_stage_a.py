#!/usr/bin/env python3
"""G1 Stage A: same-direction random-entry benchmark on development data (GOLD-G1-VALIDATION-PROTOCOL-v1).

Owner-approved 2026-11-04. Diagnostic on already-used 2025 development data, not validation.
G1's rules and results are not changed; G1 itself is not rerun except as the simulator's
reproduction check, which must match all 83 saved trades exactly before any random entry is read.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_g1_stage_a.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_g1_stage_a.py --register
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_g1_stage_a.py --run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import g1_protocol, registry_events as events, session_engine as se, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

G1_DIR = ROOT / "reports/futures/claude_research/gold_sessions_v1"
OUT = ROOT / "reports/futures/claude_research/gold_g1_stage_a_v1"
NAME = "GOLD-G1-STAGE-A-v1"
TRIAL = "TF-GOLD-SESSION-G1-STAGEA-RANDOM-ENTRY-v1"
REPLICATIONS, SEED = 10000, 20261104
FEE = 1.92
COST_LEVELS = [{"label": "provisional $1.92", "fee": 1.92, "extra_ticks_per_side": 0},
               {"label": "$2.50", "fee": 2.50, "extra_ticks_per_side": 0},
               {"label": "$2.50 + 1 tick a side (registered stress)", "fee": 2.50, "extra_ticks_per_side": 1},
               {"label": "$3.00 + 1 tick a side", "fee": 3.00, "extra_ticks_per_side": 1},
               {"label": "$4.00 + 2 ticks a side", "fee": 4.00, "extra_ticks_per_side": 2}]
SPEC = {
    "name": NAME, "trial": TRIAL, "protocol": g1_protocol.NAME, "protocol_sha256": g1_protocol.protocol_sha256(),
    "strategy": "TF-GOLD-SESSION-G1-v1", "data": "Admission v3 development sessions only, as used by gold_sessions_v1. No new data",
    "matched_null": {
        "sessions": "Exactly G1's 83 trade sessions, one trade each (same frequency)",
        "direction": "G1's direction on that session",
        "entry": "Signal time drawn uniformly from the 23 five-minute bar ends in G1's window (end after 08:05 and at most 10:00 Europe/London); entry at the open of the first minute starting at or after it, 1 adverse tick, as the engine",
        "stop": "G1's actual stop distance in price on that session, from the random entry",
        "target": "2R from the random entry, as G1", "time_exit": "08:15 America/New_York, as G1",
        "exit_rules": "Identical to replay_session_anchor_v1: stop only on the entry minute; stop first if both touched; gap through stop fills at the open; target needs 1 tick through; time exit at last minute close - 1 tick",
        "quantity": "G1's quantity on that session (same exposure)", "costs": "Same fee per contract as G1"},
    "reproduction_check": "Simulating each session at G1's own signal time must reproduce all 83 G1 trades exactly (entry, exit, reason, net); otherwise stop with no result",
    "replications": REPLICATIONS, "seed": SEED, "rng": "numpy.random.default_rng(seed).integers(0, 23, size=(replications, 83))",
    "primary_statistic": "Total net USD at the provisional fee (equivalent to mean net per trade: trade count is fixed)",
    "p_value": "One-sided, (1 + count of replications with total >= G1) / (1 + replications)",
    "secondary_reported": ["G1 percentile of total net", "Max closed drawdown: share of replications with drawdown <= G1's",
                           "Risk-adjusted: mean/sd of net per trade, G1 percentile", "Distribution quantiles 1, 5, 25, 50, 75, 95, 99"],
    "cost_sensitivity": COST_LEVELS,
    "cost_note": "G1 and every replication trade the same sessions and quantities, so a fee or slippage change shifts G1 and the whole distribution equally: p is unchanged. Sensitivity applies to G1's absolute net",
    "multiple_testing": "G1 was the best of 6 session hypotheses (after 12 Phase 1 presets). Reported beside the gate: selection-adjusted p = min(1, 6p), and the registry trial count. Neither is used as the gate, which is the protocol's p < 0.10",
    "classification": {
        "SUPPORTED_FOR_NEXT_STAGE": "p < 0.10 at the provisional fee AND G1 total net > 0 at the registered stress ($2.50 + 1 tick a side)",
        "INCONCLUSIVE": "p < 0.10 but G1 total net <= 0 at the registered stress",
        "NO_SUPPORTED_EDGE": "p >= 0.10"},
    "after": "SUPPORTED_FOR_NEXT_STAGE permits only a Stage B proposal for owner approval. Nothing proceeds automatically",
    "fee_status": "PROVISIONAL (GOLD-MGC-COSTS-v1-STATUS-1)",
}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")


def market():
    adm = json.loads((ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_v3.json").read_text())
    if sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot hash changed")
    table = pd.read_csv(ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_sessions_v3.csv")
    return se.Market(pd.read_csv(ROOT / adm["snapshot"]), table), adm["snapshot_sha256"]


def candidates(s):
    a08, a10 = se.at(s, "08:00", se.LON), se.at(s, "10:00", se.LON)
    return [t for t in range(a08 + 10 * se.MIN, a10 + 1, 5 * se.MIN)]  # bar ends after 08:05 up to 10:00 London: 23


def simulate(m, s, signal_end, d, dist, qty, fee=FEE):
    """One trade, exactly as replay_session_anchor_v1 manages it after entry."""
    data = m.data[s]
    end = min(se.at(s, "08:15", se.ET), se.at(s, "16:55", se.ET))
    i, j = m.window(s, signal_end, end)
    if j <= i:
        return None
    entry = se.ticks(float(data["open"][i]) + d * se.TICK)
    stop = se.ticks(entry - d * dist)
    target = se.toward(entry + 2 * (entry - stop), entry)
    exit_price = reason = exit_k = None
    for k in range(i, j):
        o, h, l = float(data["open"][k]), float(data["high"][k]), float(data["low"][k])
        adverse, favourable = (l, h) if d == 1 else (h, l)
        if k > i and d * (o - stop) <= 0:
            exit_price, reason, exit_k = o, "STOP_GAP", k; break
        if d * (adverse - stop) <= 0:
            exit_price, reason, exit_k = se.ticks(stop - d * se.TICK), "STOP", k; break
        if k > i and d * (favourable - target) >= se.TICK - 1e-9:
            exit_price, reason, exit_k = target, "TARGET", k; break
    if exit_price is None:
        exit_price, reason, exit_k = se.ticks(float(data["close"][j - 1]) - d * se.TICK), "TIME_EXIT", j - 1
    net = d * (exit_price - entry) * se.POINT * qty - fee * qty
    return {"entry_time": se.iso(int(data["ts_ns"][i])), "exit_time": se.iso(int(data["ts_ns"][exit_k])), "entry": entry, "stop": stop,
            "target": target, "exit": exit_price, "reason": reason, "quantity": qty, "net": net}


def max_dd(nets):
    eq = np.cumsum(nets, axis=-1)
    peak = np.maximum.accumulate(np.concatenate([np.zeros(eq.shape[:-1] + (1,)), eq], axis=-1), axis=-1)[..., 1:]
    return (peak - eq).max(axis=-1)


def build_plan():
    _, snap = market()
    g1 = json.loads((G1_DIR / "runs/TF-GOLD-SESSION-G1-v1/result.json").read_text())
    return {**SPEC, "spec_sha256": events.digest(SPEC), "snapshot_sha256": snap,
            "g1_result_sha256": sha(G1_DIR / "runs/TF-GOLD-SESSION-G1-v1/result.json"), "g1_trades": len(g1["trades"]),
            "sources": {str(Path(p).relative_to(ROOT)): sha(p) for p in (__file__, se.__file__)}}


def register(plan):
    events.require("research_decision", g1_protocol.NAME)
    if OUT.exists() or any(r.get("strategy_id") == TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    events.record("research_decision", NAME, {"instrument": "MGC", **SPEC, "spec_sha256": plan["spec_sha256"]}, source="scripts/gold/run_g1_stage_a.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(hypothesis="G1's London breakout timing beats same-direction random entries in the same window, sessions, risk and exits (development data, diagnostic)",
                                 strategy_id=TRIAL, spec_sha256=plan["spec_sha256"], parameters={"plan_sha256": events.digest(plan), "replications": REPLICATIONS,
                                 "seed": SEED, "classification": SPEC["classification"]}, instrument="MGC", timeframe="5m signal grid, 1m execution",
                                 partition="gold_mgc_development_2025", status="REGISTERED_EXPLORATORY_BATCH",
                                 timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print("✅ Registered Stage A. Nothing simulated.")


def run():
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, data or G1 evidence differs from the registered plan")
    m, _ = market()
    g1 = json.loads((G1_DIR / "runs/TF-GOLD-SESSION-G1-v1/result.json").read_text())["trades"]
    # 1. Reproduction check before any random entry.
    mismatches = []
    rows = []
    for t in g1:
        d, dist = t["direction"], round(abs(t["entry"] - t["initial_stop"]), 10)
        sig = int(pd.Timestamp(t["signal_time"]).tz_convert("UTC").value)
        r = simulate(m, t["session"], sig, d, dist, t["quantity"])
        if r is None or (r["entry"], r["exit"], r["reason"].replace("STOP_GAP", "STOP_GAP")) != (t["entry"], t["exit"], t["exit_reason"]) or abs(r["net"] - t["net_pnl"]) > 1e-6:
            mismatches.append((t["session"], r, t["exit_reason"]))
        rows.append((t, d, dist, sig))
    if mismatches:
        write(OUT / "reproduction_failure.json", mismatches)
        raise SystemExit(f"⚠️ Simulator did not reproduce {len(mismatches)} G1 trades; no benchmark result")
    # 2. Outcome table: every session x every candidate entry.
    cells, table = [], np.zeros((len(rows), 23))
    for i, (t, d, dist, _) in enumerate(rows):
        cands = candidates(t["session"])
        assert len(cands) == 23
        for c, end in enumerate(cands):
            r = simulate(m, t["session"], end, d, dist, t["quantity"])
            table[i, c] = r["net"] if r else 0.0
            cells.append({"session": t["session"], "candidate": c, "signal_end": se.iso(end), "direction": d, "stop_distance": dist,
                          **(r or {"reason": "NO_ENTRY_MINUTE", "net": 0.0, "quantity": t["quantity"]})})
    missing = sum(1 for c in cells if c["reason"] == "NO_ENTRY_MINUTE")
    # 3. Replications.
    draws = np.random.default_rng(SEED).integers(0, 23, size=(REPLICATIONS, len(rows)))
    nets = table[np.arange(len(rows)), draws]                     # replications x trades, in session order
    totals = nets.sum(axis=1)
    g1_nets = np.array([t["net_pnl"] for t in g1])
    g1_total = float(g1_nets.sum())
    p = (1 + int((totals >= g1_total - 1e-9).sum())) / (1 + REPLICATIONS)
    pct = float((totals < g1_total - 1e-9).mean() * 100)
    dd, g1_dd = max_dd(nets), float(max_dd(g1_nets))
    ra = nets.mean(axis=1) / nets.std(axis=1, ddof=1)
    g1_ra = float(g1_nets.mean() / g1_nets.std(ddof=1))
    contracts = int(sum(t["quantity"] for t in g1))
    sens = [{**c, "g1_total_net_usd": g1_total - contracts * ((c["fee"] - FEE) + 2 * c["extra_ticks_per_side"] * se.TICK * se.POINT),
             "p_value": p} for c in COST_LEVELS]
    stress = next(x for x in sens if x["fee"] == 2.50 and x["extra_ticks_per_side"] == 1)["g1_total_net_usd"]
    verdict = "NO_SUPPORTED_EDGE" if p >= 0.10 else ("SUPPORTED_FOR_NEXT_STAGE" if stress > 0 else "INCONCLUSIVE")
    trials = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    q = [1, 5, 25, 50, 75, 95, 99]
    result = {"trial": TRIAL, "replications": REPLICATIONS, "seed": SEED, "sessions": len(rows), "contracts": contracts,
              "reproduction_check": "PASSED: 83 of 83 G1 trades reproduced exactly", "cells": len(cells), "cells_without_entry_minute": missing,
              "g1": {"total_net_usd": g1_total, "mean_net_per_trade_usd": float(g1_nets.mean()), "max_closed_drawdown_usd": g1_dd, "mean_over_sd": g1_ra},
              "distribution_total_net_usd": {"mean": float(totals.mean()), "sd": float(totals.std(ddof=1)), **{f"q{x}": float(np.percentile(totals, x)) for x in q}},
              "distribution_mean_net_per_trade_usd": {"mean": float(totals.mean() / len(rows)), **{f"q{x}": float(np.percentile(totals, x) / len(rows)) for x in q}},
              "distribution_max_drawdown_usd": {f"q{x}": float(np.percentile(dd, x)) for x in q},
              "distribution_mean_over_sd": {f"q{x}": float(np.percentile(ra, x)) for x in q},
              "g1_percentile_total_net": pct, "p_value_one_sided": p, "selection_adjusted_p_x6": min(1.0, 6 * p),
              "share_replications_drawdown_le_g1": float((dd <= g1_dd + 1e-9).mean()),
              "g1_percentile_mean_over_sd": float((ra < g1_ra).mean() * 100),
              "share_replications_total_net_positive": float((totals > 0).mean()),
              "cost_sensitivity": sens, "registry_trials_at_run": trials, "classification": verdict,
              "labels": ["DEVELOPMENT DATA, DIAGNOSTIC", "MGC NOT XAUUSD", "FEE PROVISIONAL"]}
    write(OUT / "outcome_table.json", {"cells": cells})
    np.save(OUT / "replication_totals.npy", totals)
    write(OUT / "results.json", result)
    registry.record_experiment_outcome(strategy_id=TRIAL, plan_sha256=events.digest(plan), status="EXPLORATORY_DEVELOPMENT_RESULT",
                                       outcome={"p_value": p, "g1_percentile": pct, "g1_total_net": g1_total, "classification": verdict,
                                                "results_sha256": sha(OUT / "results.json")}, source=str(OUT.relative_to(ROOT)),
                                       recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({k: result[k] for k in ("reproduction_check", "g1", "distribution_total_net_usd", "g1_percentile_total_net", "p_value_one_sided",
                                             "selection_adjusted_p_x6", "share_replications_drawdown_le_g1", "g1_percentile_mean_over_sd",
                                             "cells_without_entry_minute", "classification")}, indent=1))


def main():
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true"); g.add_argument("--register", action="store_true"); g.add_argument("--run", action="store_true")
    a = a.parse_args()
    if a.plan:
        p = build_plan()
        print(json.dumps({k: p[k] for k in ("spec_sha256", "snapshot_sha256", "g1_result_sha256", "g1_trades", "replications", "seed", "classification")}, indent=1))
    elif a.register:
        register(build_plan())
    else:
        run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
