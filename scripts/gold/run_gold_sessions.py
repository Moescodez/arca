#!/usr/bin/env python3
"""Gold session hypotheses G1-G6 on MGC development data (2025), replay_session_anchor_v1.

Six trials, one configuration each, frozen in src/backtest/gold/session_specs.py and registered
as GOLD-SESSION-HYPOTHESES-v1 before this script reads any bar outside 09:30-15:59 ET for a signal.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_gold_sessions.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_gold_sessions.py --register
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_gold_sessions.py --run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest.gold import registry_events as events, session_engine as se, session_hypotheses as hy, session_specs as ss, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_sessions_v1"
ADM = ROOT / "reports/futures/claude_research/gold_mgc_v1"
ADMISSION_EVENT = "GOLD-MGC-ADMISSION-FULL-SESSION-v3"
PARTITION = "gold_mgc_development_2025"
FEE = specs.COSTS["round_turn_usd"]["base"]
STRESS_PER_CONTRACT = 2 * 1 * se.TICK * se.POINT + (specs.COSTS["round_turn_usd"]["stress"] - FEE)
HYPOTHESIS = "Gold session hypothesis {hid} ({name}, {theme}) has positive net after modelled costs on MGC 2025 development data, as frozen in {spec}."


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")


def load():
    adm = json.loads((ADM / "admission_v3.json").read_text())
    reg = events.require("dataset_admission", ADMISSION_EVENT)["payload"]
    if reg["snapshot_sha256"] != adm["snapshot_sha256"] or sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot differs from the registered admission")
    table = pd.read_csv(ADM / "admission_sessions_v3.csv")
    excluded = table[(table.partition == "development") & (table.roll_event | (table.early_close == True) |  # noqa: E712
                                                           (table.calendar_reason == "window_not_fully_open"))]
    evaluation = [s for s in table[table.partition == "development"].session if s not in set(excluded.session)]
    for s in evaluation:
        if specs.partition_of(s) != "development":
            raise specs.SealedPartitionError(s)
    return adm, table, evaluation, excluded.session.tolist()


def build_plan():
    adm, table, evaluation, excluded = load()
    sources = {str(Path(p).relative_to(ROOT)): sha(p) for p in (__file__, se.__file__, hy.__file__, ss.__file__, specs.__file__, reports.__file__)}
    rows = [{"hypothesis": hid, "id": f"TF-GOLD-SESSION-{hid}-v1",
             "plan_sha256": digest({"hid": hid, "spec": ss.spec_sha256(), "data": adm["snapshot_sha256"], "model": se.MODEL,
                                    "partition": PARTITION, "cost": specs.COSTS["version"], "engine": sources["src/backtest/gold/session_engine.py"],
                                    "rules": sources["src/backtest/gold/session_hypotheses.py"]})} for hid in ss.HYPOTHESES]
    return {"version": "gold_sessions_v1", "market": "MGC", "not_xauusd": True, "model": se.MODEL, "spec_name": ss.NAME, "spec_sha256": ss.spec_sha256(),
            "partition": PARTITION, "partition_plan_sha256": specs.plan_sha256(), "admission_event": ADMISSION_EVENT,
            "data": {"snapshot": adm["snapshot"], "sha256": adm["snapshot_sha256"]},
            "evaluation_sessions": len(evaluation), "first": evaluation[0], "last": evaluation[-1], "excluded_sessions": excluded,
            "fee_round_turn": FEE, "stress_extra_per_contract": STRESS_PER_CONTRACT, "decision_rule": ss.DECISION_RULE, "sources": sources,
            "trials": rows, "broker_execution_enabled": False, "api_spend_usd": 0}


def register(plan):
    events.require("research_decision", ss.NAME)
    rows = registry.read_registry()
    known = {r.get("parameters", {}).get("plan_sha256") for r in rows if r["event_type"] == "experiment_registration"}
    ids = {r.get("strategy_id") for r in rows if r["event_type"] == "experiment_registration"}
    if {t["plan_sha256"] for t in plan["trials"]} & known or {t["id"] for t in plan["trials"]} & ids or OUT.exists():
        raise SystemExit(f"⚠️ Already registered or {OUT} exists. Nothing repeated.")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    now = datetime.now(timezone.utc).isoformat()
    for t in plan["trials"]:
        h = ss.HYPOTHESES[t["hypothesis"]]
        registry.register_experiment(hypothesis=HYPOTHESIS.format(hid=t["hypothesis"], name=h["name"], theme=h["theme"], spec=ss.NAME),
                                     strategy_id=t["id"], spec_sha256=plan["spec_sha256"],
                                     parameters={"plan_sha256": t["plan_sha256"], "hypothesis": t["hypothesis"], "definition": h, "decision_rule": ss.DECISION_RULE,
                                                 "execution_model": se.MODEL, "cost_model": specs.COSTS["version"]},
                                     instrument="MGC", timeframe="5m signals, 1m execution, session-anchored", partition=PARTITION,
                                     status="REGISTERED_EXPLORATORY_BATCH", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {len(plan['trials'])} trials. No signal computed.")


def classify(stats, stress, months):
    if stats["trades"] < 30:
        return "INSUFFICIENT_SAMPLE"
    if stats["net_usd"] <= 0 or stats["net_without_best_trade_usd"] <= 0:
        return "FAILED_ECONOMIC_HYPOTHESIS"
    if stats["trades"] >= 50 and stress > 0 and months >= 3:
        return "FURTHER_TESTING_JUSTIFIED"
    return "EXPLORATORY_CANDIDATE"


def holm(pvalues):
    known = sorted((p, i) for i, p in enumerate(pvalues) if p is not None)
    out, running = [None] * len(pvalues), 0.0
    for rank, (p, i) in enumerate(known):
        running = max(running, min(1.0, p * (len(known) - rank)))
        out[i] = running
    return out


def regimes(market):
    """Known before each session: prior range vs its 20-session median, prior 20-session direction."""
    out, ranges, closes = {}, [], []
    for s in market.order:
        d = market.data[s]
        if len(ranges) >= 21:
            med = sorted(ranges[-20:])[10]
            out[s] = f"{'high' if ranges[-1] >= med else 'low'}_volatility_{'uptrend' if closes[-1] > closes[-21] else 'downtrend'}"
        else:
            out[s] = "unclassified"
        ranges.append(float(d["high"].max() - d["low"].min()))
        closes.append(float(d["close"][-1]))
    return out


def tally(trades, key):
    out = {}
    for t in trades:
        row = out.setdefault(key(t), {"trades": 0, "net_usd": 0.0})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
    return dict(sorted(out.items()))


def run():
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip():
        raise SystemExit("⚠️ Registration changed")
    if (OUT / "results.json").exists():
        raise SystemExit("⚠️ Results exist. A completed plan is not repeated.")
    if build_plan()["trials"] != plan["trials"]:
        raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
    registered = {r.get("strategy_id") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    adm, table, evaluation, _ = load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    market = se.Market(frame, table)
    reg = regimes(market)
    cards = []
    for t in plan["trials"]:
        if t["id"] not in registered:
            raise SystemExit("⚠️ Not registered: " + t["id"])
        h = hy.ALL[t["hypothesis"]]
        eng = se.SessionEngine(market, h, evaluation, fee=FEE).run()
        again = se.SessionEngine(market, h, evaluation, fee=FEE).run()
        if again.chain != eng.chain:
            raise SystemExit("⚠️ Non-deterministic run: " + t["id"])
        stats = reports.trade_statistics(eng.trades, eng.sessions)
        contracts = sum(x["quantity"] for x in eng.trades)
        stress = stats["net_usd"] - STRESS_PER_CONTRACT * contracts
        months = tally(eng.trades, lambda x: x["session"][:7])
        reasons = Counter(d["reason"] for d in eng.decisions)
        card = {"id": t["id"], "hypothesis": t["hypothesis"], "name": ss.HYPOTHESES[t["hypothesis"]]["name"], "market": "MGC", "model": se.MODEL,
                "evaluation_sessions": len(evaluation), "statistics": stats, "contracts_traded": contracts, "stress_same_fills_net_usd": stress,
                "decision_reasons": dict(reasons), "signals": sum(v for k, v in reasons.items() if k not in {"NO_SIGNAL", "GAP_RULE", "ATR_UNAVAILABLE",
                "NO_ASIA_RANGE", "FILTER_WIDE_ASIA", "NO_SWEEP", "NO_RECLAIM", "AMBIGUOUS_SWEEP", "NO_RANGE", "PRIOR_SESSION_OTHER_CONTRACT",
                "REFERENCE_OR_SIGNAL_MINUTE_MISSING", "PRIOR_SESSIONS_OTHER_CONTRACT", "NOT_NR7", "MOVE_MINUTE_MISSING", "NO_PULLBACK"}),
                "actual_risk_over_250": sum(x["initial_risk_usd"] > 250 for x in eng.trades),
                "monthly_net_usd": {k: v["net_usd"] for k, v in months.items()}, "active_months": len(months),
                "by_regime": tally(eng.trades, lambda x: reg.get(x["session"], "unclassified")),
                "by_entry_hour_et": tally(eng.trades, lambda x: x["entry_time"][11:13] + ":00"),
                "account_status": eng.account.status, "evidence_chain": eng.chain,
                "disposition": classify(stats, stress, len(months))}
        write(OUT / "runs" / t["id"] / "result.json", eng.result())
        cards.append(card)
        print(f"📊 {t['id']}: {stats['trades']} trades, net {stats['net_usd']:.2f}, stress {stress:.2f}, PF {stats['profit_factor']}, "
              f"{card['disposition']} | {dict(reasons)}", flush=True)
    for card, p in zip(cards, holm([c["statistics"]["sign_flip_p_uncorrected"] for c in cards])):
        card["holm_p_6"] = p
    total = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    for card in cards:
        p = card["statistics"]["sign_flip_p_uncorrected"]
        card["bonferroni_p_all_trials"], card["registry_trials_at_run"] = (None if p is None else min(1.0, p * total)), total
        write(OUT / "runs" / card["id"] / "card.json", card)
        plan_sha = next(t["plan_sha256"] for t in plan["trials"] if t["id"] == card["id"])
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=plan_sha, status="EXPLORATORY_DEVELOPMENT_RESULT",
                                           outcome={"market": "MGC", "net_profit": card["statistics"]["net_usd"], "trades": card["statistics"]["trades"],
                                                    "stress_same_fills": card["stress_same_fills_net_usd"], "disposition": card["disposition"],
                                                    "holm_p_6": card["holm_p_6"], "card_sha256": sha(OUT / "runs" / card["id"] / "card.json")},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    write(OUT / "results.json", {"cards": cards, "decision_rule": ss.DECISION_RULE, "completed_at": datetime.now(timezone.utc).isoformat(),
                                 "classification": ["DEVELOPMENT RESULT ONLY", "MGC NOT XAUUSD", "COSTS UNCONFIRMED FOR ACCOUNT"]})
    print(f"✅ {len(cards)} hypotheses complete")


def main():
    parser = argparse.ArgumentParser()
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--register", action="store_true")
    g.add_argument("--run", action="store_true")
    a = parser.parse_args()
    if a.plan:
        p = build_plan()
        print(json.dumps({k: p[k] for k in ("model", "spec_sha256", "evaluation_sessions", "first", "last", "excluded_sessions", "fee_round_turn",
                                            "stress_extra_per_contract")}, indent=1))
        print([t["id"] for t in p["trials"]])
    elif a.register:
        register(build_plan())
    else:
        run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
