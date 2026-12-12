#!/usr/bin/env python3
"""R1 round-number rejection on MGC 2025 development data: one preregistered exploratory experiment.

Spec GOLD-ROUND-NUMBER-SPEC-v1 (src/backtest/gold/round_spec.py). Trials: 2R primary, 1.5R and 2.5R secondary.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/round_r1.py --plan        # reads the session table only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/round_r1.py --register    # spec decision + 3 registrations
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/round_r1.py --run         # once; refuses if results exist
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/round_r1.py --verify      # independent implementation vs saved results
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/round_r1.py --record      # disposition, only after a passing verify
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as events, replay_gold as rg, round_rules as rr, round_spec as rs, specs  # noqa: E402
from src.backtest.gold import session_engine as se, session_hypotheses as hy  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_round_r1_v1"
ADM = ROOT / "reports/futures/claude_research/gold_mgc_v1"
ADMISSION_EVENT = "GOLD-MGC-ADMISSION-FULL-SESSION-v3"
PARTITION = "gold_mgc_development_2025"
FEE = specs.COSTS["round_turn_usd"]["base"]
STRESS_FEE = specs.COSTS["round_turn_usd"]["stress"]
AUTHORIZATION = {"date": "2026-11-10", "source": "owner brief 'ARCA - GOLD EDGE DISCOVERY: FIRST ECONOMICALLY DEFENSIBLE EXPERIMENT'",
                 "text": "You are authorized to conduct ONE new, preregistered exploratory strategy experiment using only appropriately "
                         "designated, legally usable development data.",
                 "scope": "One exploratory experiment (2R primary; 1.5R and 2.5R registered secondary comparisons). No confirmatory, "
                          "validation or holdout test is authorized."}
HYPOTHESIS = ("R1 round-number rejection ({target} target): on MGC 2025 development data, fading the session's first rejected approach to a "
              "round $50 gold price earns a positive mean net R after costs, and more than at non-round placebo levels ({spec}).")
CONSTANTS = {k: getattr(rs, k) for k in ("SPACING_USD", "WINDOW_START_ET", "WINDOW_END_ET", "SHALLOW_ATR", "REJECT_ATR", "STOP_ATR",
                                         "HOLD_MINUTES", "RISK_CAP_USD", "PLACEBO_SEED", "PLACEBO_COUNT", "BOOT_SEED", "RESAMPLES")}
NOT_SIGNALS = {"NO_SIGNAL", "GAP_RULE", "ATR_UNAVAILABLE"}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")


def independent():
    spec = importlib.util.spec_from_file_location("round_r1_independent", ROOT / "scripts/gold/round_r1_independent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load():
    """Admission and the evaluation list, from the session table only. No price is read here."""
    adm = json.loads((ADM / "admission_v3.json").read_text())
    reg = events.require("dataset_admission", ADMISSION_EVENT)["payload"]
    if reg["snapshot_sha256"] != adm["snapshot_sha256"] or sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("refused: the snapshot differs from its registered admission")
    table = pd.read_csv(ADM / "admission_sessions_v3.csv")
    if set(table.partition) - {"warmup", "development"}:
        raise SystemExit("refused: the snapshot holds a partition other than warm-up and development")
    dev = table[table.partition == "development"]
    excluded = dev[dev.roll_event | (dev.early_close == True) | (dev.calendar_reason == "window_not_fully_open")]  # noqa: E712
    evaluation = [s for s in dev.session if s not in set(excluded.session)]
    for s in evaluation:
        if specs.partition_of(s) != "development":
            raise specs.SealedPartitionError(s)
    return adm, table, evaluation, excluded.session.tolist()


def sources():
    files = [Path(__file__), ROOT / "scripts/gold/round_r1_independent.py", Path(rr.__file__), Path(rs.__file__), Path(rg.__file__),
             Path(se.__file__), Path(hy.__file__), Path(specs.__file__), ROOT / "src/backtest/replay_engine.py"]
    return {str(p.resolve().relative_to(ROOT)): sha(p) for p in files}


def build_plan():
    adm, table, evaluation, excluded = load()
    src = sources()
    trials = [{"target": k, "target_r": rs.TARGETS[k], "id": rs.TRIALS[k], "role": "primary" if k == rs.PRIMARY else "secondary",
               "plan_sha256": digest({"target_r": rs.TARGETS[k], "spec": rs.spec_sha256(), "data": adm["snapshot_sha256"], "model": rs.MODEL,
                                      "partition": PARTITION, "cost": specs.COSTS["version"], "sources": src, "evaluation": evaluation})}
              for k in rs.TARGETS]
    return {"version": "gold_round_r1_v1", "market": "MGC", "not_xauusd": True, "status": "EXPLORATORY", "model": rs.MODEL,
            "spec_name": rs.NAME, "spec_sha256": rs.spec_sha256(), "spec": rs.spec(), "constants": CONSTANTS, "partition": PARTITION,
            "partition_plan_sha256": specs.plan_sha256(), "admission_event": ADMISSION_EVENT,
            "data": {"snapshot": adm["snapshot"], "sha256": adm["snapshot_sha256"]}, "evaluation_sessions": evaluation,
            "excluded_sessions": excluded, "fee_round_turn": FEE, "stress_fee_round_turn": STRESS_FEE, "sources": src, "trials": trials,
            "authorization": AUTHORIZATION, "broker_execution_enabled": False, "api_spend_usd": 0}


def register(plan):
    rows = registry.read_registry()
    known = {r.get("parameters", {}).get("plan_sha256") for r in rows if r["event_type"] == "experiment_registration"}
    ids = {r.get("strategy_id") for r in rows if r["event_type"] == "experiment_registration"}
    if {t["plan_sha256"] for t in plan["trials"]} & known or {t["id"] for t in plan["trials"]} & ids or OUT.exists():
        raise SystemExit(f"refused: already registered or {OUT} exists. Nothing repeated.")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    events.record("research_decision", rs.NAME, {"spec": rs.spec(), "spec_sha256": rs.spec_sha256(), "constants": CONSTANTS,
                                                  "trials": {t["id"]: t["plan_sha256"] for t in plan["trials"]}, "authorization": AUTHORIZATION,
                                                  "registration_sha256": sha(OUT / "registration.json"), "status": "PREREGISTERED_EXPLORATORY"},
                  source=str((OUT / "registration.json").relative_to(ROOT)))
    now = datetime.now(timezone.utc).isoformat()
    for t in plan["trials"]:
        registry.register_experiment(hypothesis=HYPOTHESIS.format(target=t["target"], spec=rs.NAME), strategy_id=t["id"],
                                     spec_sha256=plan["spec_sha256"],
                                     parameters={"plan_sha256": t["plan_sha256"], "target_r": t["target_r"], "role": t["role"],
                                                 "decision_rule": rs.SPEC["decision_rule"], "execution_model": rs.MODEL,
                                                 "cost_model": specs.COSTS["version"], "authorization": AUTHORIZATION},
                                     instrument="MGC", timeframe="5m signals, 1m execution", partition=PARTITION,
                                     status="REGISTERED_EXPLORATORY", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(f"Registered {rs.NAME} and {len(plan['trials'])} trials. No price was read.")


# --- statistics --------------------------------------------------------------------------------------------------
def stats(trades):
    if not trades:
        return {"trades": 0}
    r = np.array([t["net_r"] for t in trades])
    usd = np.array([t["net_pnl"] for t in trades])
    wins, losses = usd[usd > 0], usd[usd <= 0]
    path = np.concatenate([[0.0], np.cumsum(usd)])
    rpath = np.concatenate([[0.0], np.cumsum(r)])
    streak = best = 0
    for x in usd:
        streak = streak + 1 if x <= 0 else 0
        best = max(best, streak)
    rng = np.random.default_rng(rs.BOOT_SEED)
    flips = rng.choice(np.array([-1.0, 1.0]), size=(rs.RESAMPLES, len(r)))
    p = (1 + int(((flips * r).mean(axis=1) >= r.mean() - 1e-12).sum())) / (1 + rs.RESAMPLES)
    boot = r[rng.integers(0, len(r), size=(rs.RESAMPLES, len(r)))].mean(axis=1)
    return {"trades": len(trades), "win_rate": float((usd > 0).mean()), "net_usd": float(usd.sum()), "mean_net_r": float(r.mean()),
            "sd_net_r": float(r.std(ddof=1)) if len(r) > 1 else None, "median_net_r": float(np.median(r)),
            "ci95_mean_net_r": [float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))], "sign_flip_p_one_sided": p,
            "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
            "max_drawdown_closed_usd": float((np.maximum.accumulate(path) - path).max()),
            "max_drawdown_closed_r": float((np.maximum.accumulate(rpath) - rpath).max()), "longest_losing_streak": best,
            "net_without_best_trade_usd": float(usd.sum() - usd.max()), "mean_risk_usd": float(np.mean([t["initial_risk_usd"] for t in trades])),
            "exit_reasons": dict(Counter(t["exit_reason"] for t in trades)), "contracts": int(sum(t["quantity"] for t in trades)),
            "long": {"trades": int(sum(t["direction"] == 1 for t in trades)), "net_usd": float(sum(t["net_pnl"] for t in trades if t["direction"] == 1))},
            "short": {"trades": int(sum(t["direction"] == -1 for t in trades)), "net_usd": float(sum(t["net_pnl"] for t in trades if t["direction"] == -1))}}


def cost_ladder(trades):
    out = {}
    for fee in (FEE, STRESS_FEE):
        for extra in (0, 1, 2, 3):
            r = [(t["net_pnl"] - t["quantity"] * (2 * extra * se.TICK * se.POINT + (fee - FEE))) / t["initial_risk_usd"] for t in trades]
            usd = [t["net_pnl"] - t["quantity"] * (2 * extra * se.TICK * se.POINT + (fee - FEE)) for t in trades]
            out[f"fee_{fee:.2f}_plus_{extra}_ticks_a_side"] = {"mean_net_r": float(np.mean(r)) if r else None, "net_usd": float(sum(usd))}
    return out


def holm(pvalues):
    known = sorted((p, i) for i, p in enumerate(pvalues) if p is not None)
    out, running = [None] * len(pvalues), 0.0
    for rank, (p, i) in enumerate(known):
        running = max(running, min(1.0, p * (len(known) - rank)))
        out[i] = running
    return out


def regimes(market):
    """Known before each session (as G1-G6): prior range against its 20-session median, 20-session direction."""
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
        row = out.setdefault(key(t), {"trades": 0, "net_usd": 0.0, "sum_r": 0.0})
        row["trades"] += 1
        row["net_usd"] += t["net_pnl"]
        row["sum_r"] += t["net_r"]
    return {k: {"trades": v["trades"], "net_usd": round(v["net_usd"], 2), "mean_net_r": round(v["sum_r"] / v["trades"], 4)}
            for k, v in sorted(out.items())}


def verdict(primary, holm_p, placebo_p, stress_r, months):
    n = primary["trades"]
    if n < 50:
        return "INSUFFICIENT EVIDENCE"
    if primary["mean_net_r"] <= 0:
        return "NO SUPPORTED EDGE"
    if (n >= 100 and holm_p is not None and holm_p < 0.05 and placebo_p is not None and placebo_p < 0.05 and stress_r > 0
            and primary["net_without_best_trade_usd"] > 0 and months >= 6):
        return "PROMISING EXPLORATORY RESULT"
    return "NO SUPPORTED EDGE" if n >= 150 else "INSUFFICIENT EVIDENCE"


KEYS = ("entry_time", "exit_time", "entry", "exit", "exit_reason", "quantity")


def same_ledger(a, b):
    if len(a) != len(b):
        return False
    return all(all(x[k] == y[k] for k in KEYS) and abs(x["net_pnl"] - y["net_pnl"]) < 1e-6 for x, y in zip(a, b))


# --- run ---------------------------------------------------------------------------------------------------------
def engine_run(data, evaluation, target_r, offset, trial_id):
    eng = rr.RoundEngine(data, evaluation, rr.RoundRule(target_r, offset), trial_id).run()
    detail = {k.split("|")[0]: v.detail for k, v in eng.strategy.specs.items()}
    return eng, detail


def run():
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip():
        raise SystemExit("refused: registration changed")
    if (OUT / "results.json").exists():
        raise SystemExit("refused: results exist. A completed plan is not repeated.")
    if build_plan()["trials"] != plan["trials"]:
        raise SystemExit("refused: code, data, spec or evaluation differs from the registered plan")
    registered = {r.get("strategy_id") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if any(t["id"] not in registered for t in plan["trials"]):
        raise SystemExit("refused: a trial is not registered")
    adm, table, evaluation, _ = load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    data = rg.GoldMinuteData(frame)
    reg = regimes(se.Market(frame, table))
    ind = independent()
    snap, rules, cache = ind.Snapshot(frame), ind.rules_from(plan), {}
    cards, ledgers = [], {}
    for t in plan["trials"]:
        eng, detail = engine_run(data, evaluation, t["target_r"], 0.0, t["id"])
        again, _ = engine_run(data, evaluation, t["target_r"], 0.0, t["id"])
        if again.chain != eng.chain:
            raise SystemExit("refused: non-deterministic run " + t["id"])
        trades = eng.trades
        for x in trades:
            x.update({k: detail[x["session"]][k] for k in ("level", "level_type", "block", "atr20")})
        mine, _ = ind.run(snap, evaluation, rules, t["target_r"], 0.0, cache)
        reasons = Counter(eng.strategy.final_reason.get(s, "NOT_REACHED") for s in evaluation)
        dispositions = Counter(d["disposition"] for d in eng.decisions)
        s = stats(trades)
        months = tally(trades, lambda x: x["session"][:7])
        ladder = cost_ladder(trades)
        card = {"id": t["id"], "target": t["target"], "role": t["role"], "statistics": s, "evaluation_sessions": len(evaluation),
                "eligible_sessions": len(evaluation) - reasons.get("ATR_UNAVAILABLE", 0) - reasons.get("GAP_RULE", 0),
                "search_outcomes": dict(reasons), "signals": len(eng.decisions), "signal_dispositions": dict(dispositions),
                "cost_ladder": ladder, "stress_mean_net_r": ladder[f"fee_{STRESS_FEE:.2f}_plus_1_ticks_a_side"]["mean_net_r"],
                "monthly": months, "active_months": len(months),
                "by_regime": tally(trades, lambda x: reg.get(x["session"], "unclassified")), "by_block": tally(trades, lambda x: x["block"]),
                "by_level_type": tally(trades, lambda x: x["level_type"]), "by_direction": tally(trades, lambda x: "long" if x["direction"] == 1 else "short"),
                "frozen_account_observed": {"status": eng.account.status, "breach": eng.account.breach},
                "evidence_chain": eng.chain, "deterministic_repeat": True, "independent_ledger_identical": same_ledger(trades, mine)}
        ledgers[t["id"]] = trades
        write(OUT / "runs" / t["id"] / "trades.json", trades)
        write(OUT / "runs" / t["id"] / "decisions.json", eng.decisions)
        cards.append(card)
        print(f"{t['id']}: {s['trades']} trades, net ${s.get('net_usd', 0):.2f}, mean {s.get('mean_net_r', 0):+.3f}R, "
              f"independent identical {card['independent_ledger_identical']}", flush=True)
    for card, p in zip(cards, holm([c["statistics"].get("sign_flip_p_one_sided") for c in cards])):
        card["holm_p_3"] = p
    total = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    for card in cards:
        p = card["statistics"].get("sign_flip_p_one_sided")
        card["bonferroni_p_all_trials"], card["registry_trials_at_run"] = (None if p is None else min(1.0, p * total)), total
    # placebo benchmark (2R): first prove the independent implementation equals the engine on three placebo grids
    primary = next(c for c in cards if c["role"] == "primary")
    offsets = plan["spec"]["benchmark"]["offsets"]
    checks = []
    for off in offsets[:3]:
        eng, _ = engine_run(data, evaluation, rs.TARGETS[rs.PRIMARY], off, rs.TRIALS[rs.PRIMARY] + "-PLACEBO-CHECK")
        mine, _ = ind.run(snap, evaluation, rules, rs.TARGETS[rs.PRIMARY], off, cache)
        checks.append({"offset": off, "engine_trades": len(eng.trades), "identical": same_ledger(eng.trades, mine)})
    agreed = all(c["independent_ledger_identical"] for c in cards) and all(c["identical"] for c in checks)
    placebo = None
    if agreed:
        means = []
        for off in offsets:
            mine, _ = ind.run(snap, evaluation, rules, rs.TARGETS[rs.PRIMARY], off, cache)
            means.append({"offset": off, "trades": len(mine), "mean_net_r": float(np.mean([x["net_r"] for x in mine])) if mine else None})
        valid = [m["mean_net_r"] for m in means if m["mean_net_r"] is not None]
        actual = primary["statistics"].get("mean_net_r")
        placebo = {"grids": means, "round_mean_net_r": actual, "placebo_median_mean_net_r": float(np.median(valid)) if valid else None,
                   "placebo_p": (1 + sum(v >= actual - 1e-12 for v in valid)) / (1 + len(valid)) if actual is not None else None,
                   "engine_checks": checks}
    else:
        placebo = {"computed": False, "reason": "the independent implementation did not reproduce the engine", "engine_checks": checks}
    result = verdict(primary["statistics"], primary["holm_p_3"], placebo.get("placebo_p"), primary["stress_mean_net_r"] or -1,
                     primary["active_months"]) if primary["statistics"]["trades"] else "INSUFFICIENT EVIDENCE"
    out = {"cards": cards, "placebo_benchmark": placebo, "verdict": result, "decision_rule": rs.SPEC["decision_rule"],
           "classification": ["EXPLORATORY", "DEVELOPMENT DATA ALREADY USED BY EARLIER GOLD TRIALS", "MGC NOT XAUUSD",
                              "COSTS UNCONFIRMED FOR THE ACCOUNT", "NOT VALIDATION"], "completed_at": datetime.now(timezone.utc).isoformat()}
    write(OUT / "results.json", out)
    (OUT / "results.sha256").write_text(sha(OUT / "results.json") + "\n")
    for card in cards:
        t = next(x for x in plan["trials"] if x["id"] == card["id"])
        registry.record_experiment_outcome(strategy_id=card["id"], plan_sha256=t["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT",
                                           outcome={"market": "MGC", "trades": card["statistics"]["trades"],
                                                    "net_usd": card["statistics"].get("net_usd"), "mean_net_r": card["statistics"].get("mean_net_r"),
                                                    "holm_p_3": card["holm_p_3"], "stress_mean_net_r": card["stress_mean_net_r"],
                                                    "placebo_p": placebo.get("placebo_p") if card["role"] == "primary" else None,
                                                    "verdict": result if card["role"] == "primary" else "SECONDARY",
                                                    "results_sha256": sha(OUT / "results.json")},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({"verdict": result, "placebo_p": placebo.get("placebo_p"), "agreed": agreed}, indent=1))


def verify():
    """Independent re-computation from the raw snapshot, compared with the saved ledgers and statistics."""
    plan = json.loads((OUT / "registration.json").read_text())
    res = json.loads((OUT / "results.json").read_text())
    ok = {"registration_hash": sha(OUT / "registration.json") == (OUT / "registration.sha256").read_text().strip(),
          "results_hash": sha(OUT / "results.json") == (OUT / "results.sha256").read_text().strip()}
    adm = json.loads((ADM / "admission_v3.json").read_text())
    ok["snapshot_hash"] = sha(ROOT / adm["snapshot"]) == plan["data"]["sha256"]
    ind = independent()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    snap, rules, cache = ind.Snapshot(frame), ind.rules_from(plan), {}
    rows = {}
    for t in plan["trials"]:
        saved = json.loads((OUT / "runs" / t["id"] / "trades.json").read_text())
        mine, _ = ind.run(snap, plan["evaluation_sessions"], rules, t["target_r"], 0.0, cache)
        card = next(c for c in res["cards"] if c["id"] == t["id"])
        s = stats(mine)
        rows[t["id"]] = {"trades_identical": same_ledger(saved, mine), "trades": len(mine),
                         "mean_net_r_matches": abs(s.get("mean_net_r", 0) - card["statistics"].get("mean_net_r", 0)) < 1e-9,
                         "net_usd_matches": abs(s.get("net_usd", 0) - card["statistics"].get("net_usd", 0)) < 1e-6}
    ok["trials"] = rows
    ok["all_passed"] = (all(v for v in ok.values() if isinstance(v, bool))
                        and all(v for row in rows.values() for k, v in row.items() if k != "trades"))
    ok["checked_at"] = datetime.now(timezone.utc).isoformat()
    write(OUT / "verification.json", ok)
    print(json.dumps(ok, indent=1))
    return 0 if ok["all_passed"] else 5


def record():
    v = json.loads((OUT / "verification.json").read_text())
    if not v.get("all_passed"):
        raise SystemExit("refused: verification has not passed")
    res = json.loads((OUT / "results.json").read_text())
    primary = next(c for c in res["cards"] if c["role"] == "primary")
    events.record("research_decision", "GOLD-ROUND-R1-DISPOSITION-1",
                  {"spec": rs.NAME, "verdict": res["verdict"], "primary": primary["id"], "trades": primary["statistics"]["trades"],
                   "mean_net_r": primary["statistics"].get("mean_net_r"), "holm_p_3": primary["holm_p_3"],
                   "placebo_p": (res["placebo_benchmark"] or {}).get("placebo_p"), "results_sha256": sha(OUT / "results.json"),
                   "verification_sha256": sha(OUT / "verification.json"), "status": "EXPLORATORY",
                   "permits": "PROMISING permits only a written validation proposal; nothing else" },
                  source=str(OUT.relative_to(ROOT)))
    print("Recorded GOLD-ROUND-R1-DISPOSITION-1:", res["verdict"])


def main():
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    for flag in ("--plan", "--register", "--run", "--verify", "--record"):
        g.add_argument(flag, action="store_true")
    a = p.parse_args()
    if a.plan:
        plan = build_plan()
        print(json.dumps({k: plan[k] for k in ("model", "spec_name", "spec_sha256", "partition", "fee_round_turn", "stress_fee_round_turn")}
                         | {"evaluation_sessions": len(plan["evaluation_sessions"]), "first": plan["evaluation_sessions"][0],
                            "last": plan["evaluation_sessions"][-1], "excluded": plan["excluded_sessions"],
                            "trials": [(t["id"], t["plan_sha256"][:12]) for t in plan["trials"]]}, indent=1))
    elif a.register:
        register(build_plan())
    elif a.run:
        run()
    elif a.verify:
        return verify()
    else:
        record()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
