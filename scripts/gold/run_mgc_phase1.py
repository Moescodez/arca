#!/usr/bin/env python3
"""MGC Phase 1: the registered higher-timeframe preset family, unchanged, on MGC development data.

Twelve configurations (3 families x 5m/15m entries x 2R/3R), the same set run on MNQ and MES,
on ``replay_resting_limit_v2``. Development partition only (2025), admitted snapshot v2.
Every trial is registered before any signal is computed. No rule, threshold or parameter
is changed for gold. Results are development evidence on MGC, not XAUUSD and not validation.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_mgc_phase1.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_mgc_phase1.py --register
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_mgc_phase1.py --run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest import replay_engine as engine  # noqa: E402
from src.backtest import replay_resting_limit as resting  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_signals  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.gold import registry_events as events, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_mgc_phase1_v1"
ADMISSION = ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_v2.json"
SESSIONS = ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_sessions_v2.csv"
ADMISSION_EVENT = "GOLD-MGC-ADMISSION-WARMUP-DEV-v2"
PARTITION = "gold_mgc_development_2025"
VERSION = "v1"
PRODUCT = {"tick": specs.PRODUCT["tick"], "point": specs.PRODUCT["point"], "fee": specs.COSTS["round_turn_usd"]["base"], "max_qty": specs.PRODUCT["max_qty"]}
STRESS_EXTRA_TICKS_PER_SIDE = specs.COSTS["slippage_ticks_per_side"]["stress"] - specs.COSTS["slippage_ticks_per_side"]["base"]  # 1
STRESS_EXTRA_FEE = specs.COSTS["round_turn_usd"]["stress"] - specs.COSTS["round_turn_usd"]["base"]  # 0.58
HYPOTHESIS = ("Transfer test, not a gold-specific idea: on MGC, {family} on {tf}-minute entries with a 1-hour trend and 15-minute "
              "structure, {exit} target, has positive net after modelled costs under resting-limit execution. No rule is changed for gold.")
DECISION_RULE = ("Fixed before any signal is computed. Per configuration, the categories of cross_market_families_v1, with the futures stress "
                 "defined below in place of the equity bps: INSUFFICIENT_SAMPLE under 30 trades; FAILED_ECONOMIC_HYPOTHESIS for non-positive "
                 "net, or non-positive net without the best trade; FURTHER_TESTING_JUSTIFIED for at least 50 trades, positive net on the same "
                 "fills under the stress cost (one more tick per side and $2.50 round turn), and at least 3 active months; otherwise "
                 "EXPLORATORY_CANDIDATE. Fill counts are reported for every order rule; a zero-fill run is untested. Holm across these 12 and "
                 "Bonferroni across every registered trial in the registry are reported; neither is evidence of an edge. FURTHER_TESTING_JUSTIFIED "
                 "permits only a same-direction random-entry benchmark on development data and a validation-run proposal for owner approval. "
                 "No rule, market, window or threshold changes on results.")
COST_MODEL = {"base": f"1 adverse tick per side ($1 a tick a contract), ${PRODUCT['fee']:.2f} round turn ({specs.COSTS['version']}, {specs.COSTS['status']})",
              "stress_engine": "resting_3_ticks in the order-rule ladder; the entry limit can cancel fills, so it changes selection",
              "stress_same_fills": f"Base fills, each paying {STRESS_EXTRA_TICKS_PER_SIDE} more tick per side and ${STRESS_EXTRA_FEE:.2f} more per round turn",
              "risk": "Frozen research account model: $250 per-trade cap, $500 daily lock, 50K trailing floor. Not current Topstep rules"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def presets():
    return [{"id": f"TF-GOLD-MGC-{family}-{tf}-{exit_}-resting-v2-{VERSION}", "family": family, "tf": tf, "exit": exit_,
             "reward_risk": int(exit_[0]), "htf": True}
            for tf in (5, 15) for family in w.FAMILIES for exit_ in ("2R", "3R")]


def load_admission():
    adm = w.read(ADMISSION)
    reg = events.require("dataset_admission", ADMISSION_EVENT)["payload"]
    if reg["snapshot_sha256"] != adm["snapshot_sha256"] or w.sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot or admission differs from the registered admission")
    ps = pd.read_csv(SESSIONS)
    admitted = ps[ps.admitted]
    info = {"warmup_sessions": admitted[admitted.partition == "warmup"].session.tolist(),
            "evaluation_sessions": admitted[admitted.evaluation_eligible].session.tolist(),
            "roll_sessions": ps[(ps.partition == "development") & ps.roll_event].session.tolist()}
    for s in info["evaluation_sessions"] + info["warmup_sessions"]:
        if specs.partition_of(s) not in ("warmup", "development"):
            raise specs.SealedPartitionError(s)
    return adm, info


def build_plan():
    adm, info = load_admission()
    spec = w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    sources = {str(Path(p).relative_to(ROOT)): w.sha(p) for p in (__file__, engine.__file__, resting.__file__, reports.__file__,
                                                                  execution.__file__, research_signals.__file__, specs.__file__)}
    rows = [{"config": c, "plan_sha256": digest({"config": c, "market": "MGC", "data": adm["snapshot_sha256"], "spec": spec,
                                                 "model": resting.RestingLimitV2Engine.model, "partition": PARTITION,
                                                 "cost": specs.COSTS["version"], "decision": DECISION_RULE})} for c in presets()]
    return {"version": f"gold_mgc_phase1_{VERSION}", "market": "MGC", "not_xauusd": True, "execution_model": resting.RestingLimitV2Engine.model,
            "partition": PARTITION, "partition_plan_sha256": specs.plan_sha256(), "admission_event": ADMISSION_EVENT,
            "data": {"snapshot": adm["snapshot"], "sha256": adm["snapshot_sha256"]},
            "data_window": {"first_evaluation": info["evaluation_sessions"][0], "last_evaluation": info["evaluation_sessions"][-1],
                            "evaluation_sessions": len(info["evaluation_sessions"]), "warmup_sessions": len(info["warmup_sessions"]),
                            "roll_sessions_excluded": info["roll_sessions"]},
            "hypothesis": HYPOTHESIS, "decision_rule": DECISION_RULE, "cost_model": COST_MODEL, "product": PRODUCT, "spec_sha256": spec,
            "sources": sources, "presets": rows, "signal_version": research_signals.SIGNAL_VERSION,
            "routing": {"native": "None. Claude's TradingView grant is read-only.",
                        "external": "Admitted Massive MGC development snapshot only. Validation and holdout are not on disk.",
                        "unsupported": "Spot XAUUSD execution, real fills, account fee confirmation, independent validation, current Topstep rules."},
            "broker_execution_enabled": False, "api_spend_usd": 0}


def register(plan):
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    ids = {r.get("strategy_id") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if {p["plan_sha256"] for p in plan["presets"]} & known or {p["config"]["id"] for p in plan["presets"]} & ids or OUT.exists():
        raise SystemExit(f"⚠️ Already registered or {OUT} exists. Nothing was repeated.")
    w.write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(w.sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for p in plan["presets"]:
        c = p["config"]
        registry.register_experiment(hypothesis=HYPOTHESIS.format(family=c["family"], tf=c["tf"], exit=c["exit"]), strategy_id=c["id"],
                                     spec_sha256=plan["spec_sha256"], parameters={"plan_sha256": p["plan_sha256"], "config": c, "decision_rule": DECISION_RULE,
                                                                                 "execution_model": plan["execution_model"], "cost_model": specs.COSTS["version"]},
                                     instrument="MGC", timeframe=f"{c['tf']}m entry, 15m structure, 1h trend", partition=PARTITION,
                                     status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {len(plan['presets'])} MGC trials. No signal computed.")


def load_frame(path):
    frame = pd.read_csv(path)
    frame["bar_start_utc"] = pd.to_datetime(frame.bar_start_utc, utc=True)
    frame["bar_start_et"] = frame.bar_start_utc.dt.tz_convert("America/New_York")
    frame["session_end_date"] = frame.session_end_date.astype(str)
    return frame


def session_regimes(frame):
    """Known before each session: prior day range against its 20-day median, and prior 20-day direction."""
    daily = frame.groupby("session_end_date", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    prior = ((daily.high - daily.low) / daily.close).shift(1)
    median = prior.rolling(20).median()
    direction = daily.close.shift(1) - daily.close.shift(21)
    out = {}
    for day, p, m, d in zip(daily.index, prior, median, direction):
        out[day] = "unclassified" if np.isnan(p) or np.isnan(m) or np.isnan(d) else \
            f"{'high' if p >= m else 'low'}_volatility_{'uptrend' if d > 0 else 'downtrend'}"
    return out


def tally(trades, key):
    out = {}
    for t in trades:
        row = out.setdefault(key(t), {"trades": 0, "net_usd": 0.0})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
    return dict(sorted(out.items()))


def holm(pvalues):
    known = sorted((p, i) for i, p in enumerate(pvalues) if p is not None)
    adjusted, running = [None] * len(pvalues), 0.0
    for rank, (p, i) in enumerate(known):
        running = max(running, min(1.0, p * (len(known) - rank)))
        adjusted[i] = running
    return adjusted


def classify(stats, stress, months):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if stats["net_usd"] <= 0 or stats["net_without_best_trade_usd"] <= 0:
        return "FAILED_ECONOMIC_HYPOTHESIS"
    if stats["trades"] >= 50 and stress["net_usd"] > 0 and months >= 3:
        return "FURTHER_TESTING_JUSTIFIED"
    return "EXPLORATORY_CANDIDATE"


def run():
    plan = w.read(OUT / "registration.json")
    if w.sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip():
        raise SystemExit("⚠️ Registration changed")
    if (OUT / "results.json").exists():
        raise SystemExit("⚠️ Results exist. A completed plan is not repeated.")
    if build_plan()["presets"] != plan["presets"]:
        raise SystemExit("⚠️ Code, data or rule differs from the registered plan")
    registered = {r.get("strategy_id") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    adm, info = load_admission()
    frame = load_frame(ROOT / adm["snapshot"])
    data = engine.MinuteData(frame)
    execution.PRODUCTS["MGC"] = PRODUCT  # runtime entry only; research_execution.py is not edited
    regimes = session_regimes(frame)
    v2 = resting.RestingLimitV2Engine
    cards = []
    for p in plan["presets"]:
        config = p["config"]
        if config["id"] not in registered:
            raise SystemExit("⚠️ Not registered: " + config["id"])
        runs = resting.run_ladder(data, config, info, product="MGC", active=v2)
        base = runs["resting_1_tick"]
        retained = v2(data, config, info, product="MGC", retain_events=True).run()
        if retained.chain != base.chain:
            raise SystemExit("⚠️ Retaining events changed the chain")
        stats = reports.trade_statistics(base.trades, base.sessions)
        stress = reports.same_fill_cost(base.trades, STRESS_EXTRA_TICKS_PER_SIDE, PRODUCT["tick"], PRODUCT["point"])
        stress["net_usd"] -= STRESS_EXTRA_FEE * sum(t["quantity"] for t in base.trades)
        stress["extra_fee_per_round_turn"] = STRESS_EXTRA_FEE
        months = tally(base.trades, lambda t: t["session"][:7])
        card = {"id": config["id"], "market": "MGC", "family": config["family"], "tf": config["tf"], "exit": config["exit"],
                "execution_model": v2.model, "signals": len(base.decisions), "statistics": stats, "stress_same_fills": stress,
                "fill_rules": {n: {k: v for k, v in reports.eligibility_row(n, r.trades, r.decisions).items() if k != "fills_on_sessions"} for n, r in runs.items()},
                "contracts_traded": int(sum(t["quantity"] for t in base.trades)),
                "monthly_net_usd": {k: v["net_usd"] for k, v in months.items()}, "active_months": len(months),
                "by_regime": tally(base.trades, lambda t: regimes.get(t["session"], "unclassified")),
                "by_entry_hour": tally(base.trades, lambda t: t["entry_time"][11:13] + ":00"),
                "decision_dispositions": dict(Counter(str(d["disposition"]) for d in base.decisions)),
                "account_status": base.account.status, "uncertainty_flags": sum(len(t["uncertainty"]) for t in base.trades),
                "evidence_chain": base.chain, "disposition": classify(stats, stress, len(months))}
        target = OUT / "runs" / config["id"]
        w.write(target / "base.json", base.result())
        w.write(target / "card.json", card)
        cards.append(card)
        print(f"📊 {config['id']}: {stats['trades']} trades, net {stats['net_usd']:.2f}, stress {stress['net_usd']:.2f}, "
              f"PF {stats['profit_factor']}, {card['disposition']}", flush=True)
    for card, adjusted in zip(cards, holm([c["statistics"]["sign_flip_p_uncorrected"] for c in cards])):
        card["holm_p_12"] = adjusted
    total_trials = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    for card in cards:
        p = card["statistics"]["sign_flip_p_uncorrected"]
        card["bonferroni_p_all_trials"] = None if p is None else min(1.0, p * total_trials)
        card["registry_trials_at_run"] = total_trials
        w.write(OUT / "runs" / card["id"] / "card.json", card)
        plan_sha = next(x["plan_sha256"] for x in plan["presets"] if x["config"]["id"] == card["id"])
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=plan_sha, status="EXPLORATORY_DEVELOPMENT_RESULT",
                                           outcome={"market": "MGC", "net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"],
                                                    "stress_same_fills": card["stress_same_fills"]["net_usd"], "disposition": card["disposition"],
                                                    "holm_p_12": card["holm_p_12"], "card_sha256": w.sha(OUT / "runs" / card["id"] / "card.json")},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    w.write(OUT / "results.json", {"cards": cards, "data_window": plan["data_window"], "decision_rule": DECISION_RULE,
                                   "completed_at": datetime.now(timezone.utc).isoformat(),
                                   "classification": ["DEVELOPMENT RESULT ONLY", "MGC NOT XAUUSD", "COSTS UNCONFIRMED FOR ACCOUNT"]})
    print(f"✅ {len(cards)} configurations complete")


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", action="store_true")
    group.add_argument("--register", action="store_true")
    group.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.plan:
        p = build_plan()
        print(json.dumps({k: p[k] for k in ("execution_model", "data_window", "product", "cost_model")}, indent=1))
        print([x["config"]["id"] for x in p["presets"]])
        return 0
    if args.register:
        register(build_plan())
        return 0
    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
