#!/usr/bin/env python3
"""G1-G6 causal data-gap audit: the saved coverage oracle against a causal coverage rule. Engineering diagnostic.

The original gap rule (session_engine.Market.coverage_ok via session_hypotheses.gap_ok) judged each hypothesis window,
including minutes after the decision, by whether bars existed: >= 98% of minutes and no gap over 5 minutes. A trader at
the decision clock cannot know whether later minutes will exist. The causal rule applies the same thresholds to the part
of the window already elapsed at the decision clock (replay_gold.ClockMarket.coverage_ok without an oracle).

Arm A, ORACLE: the event-clock replay with the flagged oracle. It must reproduce all 264 saved trades first.
Arm B, CAUSAL: identical in data, sessions, G1-G6 rules, contracts, costs, slippage, account and risk; only the coverage
rule differs. Both arms use the completed-bar guard (end of a 5-minute bar <= clock), which is neutral for arm A.

No new data, no sealed holdout, no parameter change, no optimization. Not validation: the 2025 development year has been
used. Registered before the first causal run on real data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/causal_coverage_audit.py --plan | --register | --run | --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import reproduce_gold_replay as repro  # noqa: E402
import run_gold_sessions as batch  # noqa: E402
import verify_gold_replay as vg  # noqa: E402
from src.backtest import execution_reports as reports  # noqa: E402
from src.backtest.gold import registry_events as events, replay_gold as rg, session_engine as se, session_hypotheses as hy, session_specs as ss, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_causal_coverage_v1"
SAVED = CR / "gold_sessions_v1"
NAME = "GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1"
TRIAL = "TF-GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1"
FINDINGS = "GOLD-SESSIONS-V1-CAUSAL-COVERAGE-FINDINGS-1"
HIDS = ["G1", "G2", "G3", "G4", "G5", "G6"]
KEY = ("session", "entry_time", "direction")

SPEC = {
    "instrument": "MGC", "not_xauusd": True, "classification": "ENGINEERING_DIAGNOSTIC: methodological correction of the gap rule; not a strategy trial and not validation",
    "question": "Did the saved G1-G6 results depend on knowing, at the decision, whether later minutes of the hypothesis window would exist?",
    "original_rule": "session_engine.Market.coverage_ok(s, a, b) over the whole hypothesis window [a, b), including minutes after the decision: >= 98% of minutes present and no gap > 5 minutes. Called by session_hypotheses.gap_ok in G1-G6; a failure ends the session with GAP_RULE",
    "causal_rule": "The same thresholds over [a, min(b, clock)), where clock is the end of the minute just closed at the decision. Later minutes are not consulted. Re-applied at each candidate decision time; a failure ends the session with GAP_RULE",
    "known_asymmetry": "The causal rule can admit a session the oracle refused (the gap lies after the decision) and can refuse one the oracle admitted (missing minutes concentrated in the short known prefix make it fall under 98%). Both directions are reported; the thresholds are not changed",
    "held_identical": ["admitted snapshot GOLD-MGC-ADMISSION-FULL-SESSION-v3", "evaluation sessions of gold_sessions_v1", "G1-G6 rules (GOLD-SESSION-HYPOTHESES-v1)",
                       "front contract and roll rule v2", "costs GOLD-MGC-COSTS-v1 ($1.92 base, stress $2.50 + 1 tick a side)", "1 adverse tick slippage",
                       "frozen research account ($250 cap, $500 daily lock, $2,000 trailing floor)", "execution gold_batch_compat_v1, flat 16:55 ET",
                       "completed-bar guard in both arms", "deterministic: no random seed"],
    "acceptance": "Arm A must reproduce all 264 saved trades with 0 field differences before arm B is read; otherwise stop",
    "measures": ["trades per hypothesis and in total", "trades only in A, only in B, and matched trades with any field difference",
                 "net P&L, expectancy ($ and R), profit factor, max closed-trade drawdown, same-fill stress net",
                 "account status and breach", "GAP_RULE sessions in each arm and every transition, with its cause",
                 "arm B trades held across missing minutes (execution uncertain) and signals seen late",
                 "the saved decision rule re-applied to arm B, and Holm p across the 6"],
    "interpretation": {
        "per_hypothesis": "UNAFFECTED if the trade lists are identical in every field; otherwise AFFECTED",
        "material": "A hypothesis's saved conclusion is INVALIDATED if, on arm B, its decision-rule classification changes, its account status changes, or the sign of its net changes. Otherwise CONCLUSION_STANDS. All figures are reported either way",
        "registry": "Saved results are never edited. A findings annotation is appended naming any invalidated conclusion"},
    "not_rerun": "G1 Stage A, F1 and P1 are not rerun here. Stage A inherited G1's sessions; its status is stated from the result",
    "partition": "development 2025 only; validation (consumed) and the sealed holdout are not read",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def build_plan():
    adm, table, evaluation, excluded = batch.load()
    srcs = [Path(__file__), Path(rg.__file__), Path(hy.__file__), Path(se.__file__), Path(ss.__file__), Path(specs.__file__), ROOT / "src/backtest/replay_engine.py"]
    return {"name": NAME, "trial": TRIAL, "spec": SPEC, "spec_sha256": events.digest(SPEC), "model": rg.COMPAT_MODEL,
            "snapshot": adm["snapshot"], "snapshot_sha256": adm["snapshot_sha256"], "evaluation_sessions": len(evaluation),
            "evaluation_sha256": events.digest(evaluation), "excluded_sessions": excluded, "hypothesis_spec_sha256": ss.spec_sha256(),
            "cost_model": specs.COSTS["version"], "saved_registration_sha256": sha(SAVED / "registration.json"),
            "saved_results": {h: sha(SAVED / f"runs/TF-GOLD-SESSION-{h}-v1/result.json") for h in HIDS},
            "sources": {str(p.relative_to(ROOT)): sha(p) for p in srcs}, "broker_execution_enabled": False, "api_spend_usd": 0}


def register():
    if OUT.exists() or any(r.get("strategy_id") == TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    events.require("research_decision", "GOLD-SESSIONS-V1-COVERAGE-LOOKAHEAD-NOTE-1")
    plan = build_plan()
    events.record("research_decision", NAME, {**SPEC, "spec_sha256": plan["spec_sha256"], "plan_sha256": events.digest(plan)}, source="scripts/gold/causal_coverage_audit.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(hypothesis="The saved G1-G6 development results do not depend on the non-causal coverage oracle (engineering diagnostic, not a strategy trial)",
                                 strategy_id=TRIAL, spec_sha256=plan["spec_sha256"],
                                 parameters={"plan_sha256": events.digest(plan), "arms": ["oracle", "causal"], "hypotheses": HIDS,
                                             "classification": SPEC["classification"], "interpretation": SPEC["interpretation"]},
                                 instrument="MGC", timeframe="5m signals, 1m execution, session-anchored", partition=batch.PARTITION,
                                 status="REGISTERED_ENGINEERING_DIAGNOSTIC", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print("✅ Registered the causal coverage audit. Nothing run on real data.")


def stats_for(trades, evaluation):
    by = Counter()
    for t in trades:
        by[t["session"]] += t["net_pnl"]
    sessions = [{"session": s, "net_pnl": float(by.get(s, 0.0))} for s in evaluation]
    st = reports.trade_statistics(trades, sessions)
    contracts = sum(t["quantity"] for t in trades)
    stress = st["net_usd"] - batch.STRESS_PER_CONTRACT * contracts
    months = len({t["session"][:7] for t in trades})
    return st, stress, months, batch.classify(st, stress, months)


def missing_inside(data, t):
    """Missing minutes between a trade's entry and exit minutes (same session), from the replay's gap log."""
    lo = data.iso_et.index(t["entry_time"], data.session_start[t["session"]])
    hi = data.iso_et.index(t["exit_time"], lo)
    gaps = [data.gaps[i] for i in range(lo + 1, hi + 1) if i in data.gaps]
    return sum(gaps), max(gaps, default=0)


def run():
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, data or saved evidence differs from the registered plan")
    if not any(r.get("strategy_id") == TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Not registered")
    adm, table, evaluation, _ = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    full = se.Market(frame, table)
    data = rg.GoldMinuteData(frame)
    oracle = rg.oracle_from(full)
    out, trades_out = {}, []
    for hid in HIDS:
        saved = json.loads((SAVED / f"runs/TF-GOLD-SESSION-{hid}-v1/result.json").read_text())
        card = json.loads((SAVED / f"runs/TF-GOLD-SESSION-{hid}-v1/card.json").read_text())
        a = rg.GoldReplayEngine(data, hid, evaluation, "oracle", oracle).run()
        diffs = [(i, k) for i, (x, y) in enumerate(zip(a.trades, saved["trades"])) for k in repro.FIELDS if not repro.same(x.get(k), y.get(k))]
        if len(a.trades) != len(saved["trades"]) or diffs:
            raise SystemExit(f"⚠️ Arm A does not reproduce {hid}; stopping before arm B")
        st_check = stats_for(a.trades, evaluation)
        if st_check[3] != card["disposition"] or abs(st_check[0]["net_usd"] - card["statistics"]["net_usd"]) > 1e-6:
            raise SystemExit(f"⚠️ Arm A statistics do not reproduce the saved card for {hid}; stopping before arm B")
        b = rg.GoldReplayEngine(data, hid, evaluation, "causal").run()
        ka = {tuple(t[k] for k in KEY): t for t in a.trades}
        kb = {tuple(t[k] for k in KEY): t for t in b.trades}
        changed = [k for k in ka.keys() & kb.keys() if any(not repro.same(ka[k].get(f), kb[k].get(f)) for f in repro.FIELDS if f != "cumulative_net")]
        ra, rb = a.strategy.final_reason, b.strategy.final_reason
        transitions = []
        for s in evaluation:
            ga, gb = ra.get(s) == "GAP_RULE", rb.get(s) == "GAP_RULE"
            if ga != gb:
                transitions.append({"session": s, "oracle": ra.get(s), "causal": rb.get(s),
                                    "cause": "gap after the decision clock: oracle refused, causal admitted" if ga else
                                             "known prefix under 98% at the decision: oracle admitted, causal refused",
                                    "oracle_trade": any(k[0] == s for k in ka), "causal_trade": any(k[0] == s for k in kb)})
        st_a, stress_a, months_a, cls_a = stats_for(a.trades, evaluation)
        st_b, stress_b, months_b, cls_b = stats_for(b.trades, evaluation)
        uncertain = []
        for t in b.trades:
            n, longest = missing_inside(data, t)
            if n:
                uncertain.append({"session": t["session"], "entry_time": t["entry_time"], "exit_time": t["exit_time"], "missing_minutes": n, "longest_gap": longest,
                                  "exit_reason": t["exit_reason"], "net_pnl": t["net_pnl"], "only_in_causal": tuple(t[k] for k in KEY) not in ka})
        late = [t for t in b.trades if t["entry_time"] != t["signal_time"]]
        status_changed = [a.account.status, a.account.breach] != [b.account.status, b.account.breach]
        sign_changed = (st_a["net_usd"] > 0) != (st_b["net_usd"] > 0)
        verdict = "INVALIDATED" if (cls_b != card["disposition"] or status_changed or sign_changed) else "CONCLUSION_STANDS"
        out[hid] = {"saved_disposition": card["disposition"], "oracle_reproduces_saved": True,
                    "trades": {"oracle": len(a.trades), "causal": len(b.trades), "only_oracle": sorted(ka.keys() - kb.keys()),
                               "only_causal": sorted(kb.keys() - ka.keys()), "matched_with_field_change": sorted(changed)},
                    "affected": bool(ka.keys() ^ kb.keys() or changed),
                    "net_usd": {"oracle": st_a["net_usd"], "causal": st_b["net_usd"]},
                    "expectancy_usd": {"oracle": st_a["expectancy_usd"], "causal": st_b["expectancy_usd"]},
                    "expectancy_r": {"oracle": st_a["expectancy_r"], "causal": st_b["expectancy_r"]},
                    "profit_factor": {"oracle": st_a["profit_factor"], "causal": st_b["profit_factor"]},
                    "max_drawdown_closed_usd": {"oracle": st_a["max_drawdown_closed_usd"], "causal": st_b["max_drawdown_closed_usd"]},
                    "stress_net_usd": {"oracle": stress_a, "causal": stress_b},
                    "net_without_best_trade_usd": {"oracle": st_a["net_without_best_trade_usd"], "causal": st_b["net_without_best_trade_usd"]},
                    "active_months": {"oracle": months_a, "causal": months_b},
                    "sign_flip_p": {"oracle": st_a["sign_flip_p_uncorrected"], "causal": st_b["sign_flip_p_uncorrected"]},
                    "classification": {"oracle_recomputed": cls_a, "causal": cls_b},
                    "account": {"oracle": [a.account.status, a.account.breach], "causal": [b.account.status, b.account.breach]},
                    "gap_rule_sessions": {"oracle": sum(v == "GAP_RULE" for v in ra.values()), "causal": sum(v == "GAP_RULE" for v in rb.values())},
                    "gap_rule_transitions": transitions, "causal_trades_across_missing_minutes": uncertain, "causal_signals_seen_late": len(late),
                    "decisions": {"oracle": dict(Counter(d["disposition"] for d in a.decisions)), "causal": dict(Counter(d["disposition"] for d in b.decisions))},
                    "evidence_chain": {"oracle": a.chain, "causal": b.chain}, "verdict": verdict}
        for arm, eng in (("oracle", a), ("causal", b)):
            trades_out += [{"arm": arm, **{k: t.get(k) for k in repro.FIELDS}} for t in eng.trades]
        print(f"{'⚖️ ' if out[hid]['affected'] else '✅'} {hid}: trades {len(a.trades)} → {len(b.trades)}, net {st_a['net_usd']:.2f} → {st_b['net_usd']:.2f}, "
              f"GAP_RULE {out[hid]['gap_rule_sessions']['oracle']} → {out[hid]['gap_rule_sessions']['causal']}, {card['disposition']} → {cls_b}: {verdict}", flush=True)
    for hid, p in zip(HIDS, batch.holm([out[h]["sign_flip_p"]["causal"] for h in HIDS])):
        out[hid]["holm_p_6_causal"] = p
    total = {"oracle": sum(out[h]["trades"]["oracle"] for h in HIDS), "causal": sum(out[h]["trades"]["causal"] for h in HIDS),
             "net_oracle": sum(out[h]["net_usd"]["oracle"] for h in HIDS), "net_causal": sum(out[h]["net_usd"]["causal"] for h in HIDS),
             "affected_trades": sum(len(out[h]["trades"]["only_oracle"]) + len(out[h]["trades"]["only_causal"]) + len(out[h]["trades"]["matched_with_field_change"]) for h in HIDS),
             "invalidated": [h for h in HIDS if out[h]["verdict"] == "INVALIDATED"]}
    pd.DataFrame(trades_out).to_csv(OUT / "trades_by_arm.csv", index=False)
    result = {"name": NAME, "trial": TRIAL, "plan_sha256": events.digest(plan), "per_hypothesis": out, "total": total,
              "registry_trials_at_run": sum(r["event_type"] == "experiment_registration" for r in registry.read_registry()),
              "classification": SPEC["classification"], "run_at": datetime.now(timezone.utc).isoformat()}
    write(OUT / "results.json", result)
    registry.record_experiment_outcome(strategy_id=TRIAL, plan_sha256=events.digest(plan), status="ENGINEERING_DIAGNOSTIC_RESULT",
                                       outcome={"market": "MGC", **{k: v for k, v in total.items()}, "results_sha256": sha(OUT / "results.json")},
                                       source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps(total, indent=1, default=str))


def verify():
    """Independent of the comparison: causal trades re-checked against the minutes, prefix (look-ahead) audit on all six
    in causal mode, determinism, partition and session checks, and figures recomputed from the saved trade file."""
    res = json.loads((OUT / "results.json").read_text())
    adm, table, evaluation, excluded = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    data = rg.GoldMinuteData(frame)
    et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
    bars = {(r.session, t.isoformat()): r for r, t in zip(frame.itertuples(), et)}
    saved = pd.read_csv(OUT / "trades_by_arm.csv")
    fails, report = [], {"trade_checks": {}, "prefix_audit": {}, "determinism": {}, "recomputed": {}, "sessions": {}}
    rng = np.random.default_rng(20261105)
    cuts = sorted(set(rng.integers(1000, data.n - 1, size=6).tolist()))
    ev = set(evaluation)
    for hid in HIDS:
        eng = rg.GoldReplayEngine(data, hid, evaluation, "causal").run()
        if eng.chain != res["per_hypothesis"][hid]["evidence_chain"]["causal"]:
            fails.append((hid, "causal chain differs from the recorded run"))
        again = rg.GoldReplayEngine(data, hid, evaluation, "causal").run()
        report["determinism"][hid] = again.chain == eng.chain
        if again.chain != eng.chain:
            fails.append((hid, "non-deterministic"))
        f = vg.check_trades(eng.trades, bars)
        report["trade_checks"][hid] = {"trades": len(eng.trades), "failures": f[:10]}
        fails += f
        bad_sessions = [t["session"] for t in eng.trades if t["session"] not in ev or t["session"] in excluded or specs.partition_of(t["session"]) != "development"]
        report["sessions"][hid] = {"outside_evaluation_or_excluded": bad_sessions}
        fails += [(hid, "session", s) for s in bad_sessions]
        rows = saved[(saved.arm == "causal") & (saved.hypothesis == hid)]
        net = float(rows.net_pnl.sum())
        report["recomputed"][hid] = {"trades": len(rows), "net_usd": net}
        if len(rows) != res["per_hypothesis"][hid]["trades"]["causal"] or abs(net - res["per_hypothesis"][hid]["net_usd"]["causal"]) > 1e-6:
            fails.append((hid, "saved trade file disagrees with results"))
        ref, done, disagree = rg.GoldReplayEngine(data, hid, evaluation, "causal"), 0, []
        for cut in cuts:
            ref.step(cut - done); done = cut
            part = rg.GoldReplayEngine(rg.GoldMinuteData(frame.iloc[:cut]), hid, evaluation, "causal")
            part.step(cut)
            if part.chain != ref.chain or [t["exit_time"] for t in part.trades] != [t["exit_time"] for t in ref.trades]:
                disagree.append(cut)
        report["prefix_audit"][hid] = {"cuts": len(cuts), "disagreements": disagree}
        fails += [(hid, "prefix", c) for c in disagree]
        print(f"{'✅' if not [x for x in fails if x[0] == hid] else '❌'} {hid}: {len(eng.trades)} causal trades checked, prefix cuts {len(cuts)}, deterministic {report['determinism'][hid]}", flush=True)
    report["verified"], report["failures"] = not fails, fails[:20]
    write(OUT / "verification.json", report)
    print("verified" if not fails else f"FAILED: {fails[:5]}")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--register", action="store_true")
    g.add_argument("--run", action="store_true")
    g.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps(build_plan(), indent=1, default=str))
    elif a.register:
        register()
    elif a.run:
        run()
    else:
        return verify()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
