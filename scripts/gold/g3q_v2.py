#!/usr/bin/env python3
"""GOLD-G3-QUIET-SPEC-v2 runner. Part A (primary, GC PROXY) and Part B (reported MGC execution) on 2019-01-02..2024-10-31.

    .venv/bin/python scripts/gold/g3q_v2.py --plan
    .venv/bin/python scripts/gold/g3q_v2.py --register              # v2 spec + trial; v1 recorded as withdrawn unrun
    .venv/bin/python scripts/gold/g3q_v2.py --run --approved DATE   # the single run, with the owner's go-ahead
    .venv/bin/python scripts/gold/g3q_v2.py --verify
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

import run_gold_sessions as batch  # noqa: E402  (STRESS_PER_CONTRACT)
import verify_gold_replay as vg  # noqa: E402
from src.backtest.gold import entry_filters as ef, f1_provider as fp, g3q_analysis as qa, g3q_spec as v1, g3q_spec_v2 as spec  # noqa: E402
from src.backtest.gold import hist_calendar as hc, registry_events as events, replay_dual as rd, replay_gold as rg, session_engine as se  # noqa: E402
from src.backtest.gold import hist_specs as hs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_g3_quiet_v2"
COEF = CR / "gold_f1_v1/coefficients.json"
GC_ADM, MGC_ADM = "GOLD-GC-HIST-ADMISSION-v1-history", "GOLD-MGC-HIST-ADMISSION-v2-history"
GC_TABLE, MGC_TABLE = CR / "gold_gc_hist_v1/admission_sessions_history_v1.csv", CR / "gold_mgc_hist_v1/admission_sessions_history_v2.csv"
SOURCES = ["scripts/gold/g3q_v2.py", "src/backtest/gold/g3q_spec_v2.py", "src/backtest/gold/replay_dual.py", "scripts/gold/admit_databento_gc.py",
           "scripts/gold/admit_databento_mgc.py", "scripts/gold/databento_gc.py", "src/backtest/gold/gc_hist.py", "src/backtest/gold/g3q_analysis.py",
           "src/backtest/gold/f1s_analysis.py", "src/backtest/gold/entry_filters.py", "src/backtest/gold/f1_provider.py", "src/backtest/gold/f1_features.py",
           "src/backtest/gold/f1_eval.py", "src/backtest/gold/hist_calendar.py", "src/backtest/gold/hist_specs.py", "src/backtest/gold/replay_gold.py",
           "src/backtest/gold/session_hypotheses.py", "src/backtest/gold/session_engine.py", "src/backtest/gold/contracts.py", "src/backtest/replay_engine.py",
           "scripts/gold/verify_gold_replay.py", "scripts/gold/verify_databento_admission.py"]
FIELDS = ["session", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason", "quantity",
          "gross_pnl", "fees", "net_pnl", "initial_risk_usd", "net_r", "planned_risk_usd", "replay_mfe_points", "replay_mae_points"]
LABEL_A = "GC PROXY: gold-behaviour result with MGC economics; not an MGC execution"
LABEL_B = "MGC EXECUTION (reported): simulated historical MGC fills; not proof of executable MGC profitability"


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def build_plan():
    return {"name": spec.NAME, "trial": spec.TRIAL, "spec_sha256": spec.spec_sha256(), "gc_admission": events.require("dataset_admission", GC_ADM)["payload"]["snapshot_sha256"],
            "mgc_admission": events.require("dataset_admission", MGC_ADM)["payload"]["snapshot_sha256"], "f1_coefficients_sha256": sha(COEF),
            "release_calendar": hc.RELEASE_VERSION, "seed": qa.SEED, "draws": {"primary": qa.PRIMARY_DRAWS, "benchmarks": qa.BENCH_DRAWS, "bootstrap": qa.BOOT_DRAWS},
            "min_trades": qa.MIN_TRADES, "stress_per_contract": batch.STRESS_PER_CONTRACT, "filter": {"window": 120, "percentile": 100 / 3},
            "sources": {s: sha(ROOT / s) for s in SOURCES}, "broker_execution_enabled": False}


def register():
    if (OUT / "registration.json").exists() or any(r.get("strategy_id") == spec.TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    if spec.STATUS != "APPROVED":
        raise SystemExit("⚠️ v2 is not marked approved")
    for name in ("GOLD-G3-QUIET-GC-FEASIBILITY-1", "GOLD-G3-QUIET-READINESS-1", v1.NAME):
        events.require("research_decision", name)
    if (CR / "gold_g3_quiet_v1/results.json").exists():
        raise SystemExit("⚠️ v1 has results; it cannot be withdrawn unrun")
    plan = build_plan()
    events.record("research_decision", "GOLD-G3-QUIET-SPEC-v1-WITHDRAWN-1", {
        "instrument": "MGC", "withdrawn": f"{v1.NAME} and {v1.TRIAL}", "state": "UNRUN: no signal, trade or return was ever computed",
        "reason": "NO-GO (GOLD-G3-QUIET-READINESS-1): F1 forecasts on 820 of 1,539 eligible sessions with MGC inputs, so too few quiet-day trades",
        "superseded_by": f"{spec.NAME} ({spec.TRIAL})", "approved": "owner, 2026-11-05 ('Approve v2')"}, source="scripts/gold/g3q_v2.py")
    events.record("research_decision", spec.NAME, {"instrument": "GC inputs, MGC economics and execution", **spec.SPEC, "spec_sha256": spec.spec_sha256(),
                                                    "plan_sha256": events.digest(plan), "approved": "owner, 2026-11-05 ('Approve v2')"}, source="scripts/gold/g3q_v2.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(hypothesis="G3's frozen rules on F1-quiet days, with GC inputs and MGC economics, earn positive net R per trade after stress costs on unseen 2019-01-02..2024-10-31 (GC PROXY; MGC execution reported alongside)",
                                 strategy_id=spec.TRIAL, spec_sha256=spec.spec_sha256(),
                                 parameters={"plan_sha256": events.digest(plan), "part_A": spec.SPEC["part_A_primary_gc_proxy"]["verdicts"],
                                             "part_B": spec.SPEC["part_B_reported_mgc_execution"]["classification"], "min_trades": qa.MIN_TRADES},
                                 instrument="MGC", timeframe="5m signals (GC), 1m execution, 08:20 ET forecast", partition="gold_hist_validation_2019_2024",
                                 status="REGISTERED_CONFIRMATORY", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {spec.NAME} and {spec.TRIAL}; v1 recorded as withdrawn unrun. Nothing run.")


def inputs():
    out = {}
    for key, name, table_path in (("gc", GC_ADM, GC_TABLE), ("mgc", MGC_ADM, MGC_TABLE)):
        adm = events.require("dataset_admission", name)["payload"]
        snap = ROOT / adm["snapshot"]
        if sha(snap) != adm["snapshot_sha256"]:
            raise SystemExit(f"⚠️ {key} snapshot differs from its admission")
        out[key] = (pd.read_csv(snap), pd.read_csv(table_path))
    gcf, gct = out["gc"]
    eligible = set(gct[~gct.roll_event & ~gct.early_close].session)
    evaluation = sorted(s for s in eligible if hs.partition_of(s) == "validation")
    provider = fp.F1CausalProvider(se.Market(gcf, gct[["session"]].copy()), json.loads(COEF.read_text()), hc.announcement_days(), eligible, sessions=sorted(eligible))
    return out, evaluation, provider


def arms(out, evaluation, provider):
    gc_data, mgc_data = rg.GoldMinuteData(out["gc"][0]), rg.GoldMinuteData(out["mgc"][0])
    flt = lambda: ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3)  # noqa: E731
    sid = spec.TRIAL
    a_flt = flt()
    a_quiet = rg.GoldReplayEngine(gc_data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=a_flt, strategy_id=sid).run()
    a_all = rg.GoldReplayEngine(gc_data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", strategy_id=sid).run()
    a_frozen = rg.GoldReplayEngine(gc_data, "G3", evaluation, "causal", account_mode="frozen_research_v1", forecast_provider=provider, entry_policy=flt(), strategy_id=sid).run()
    b_quiet = rd.DualStreamEngine(gc_data, mgc_data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=flt(), strategy_id=sid).run()
    b_frozen = rd.DualStreamEngine(gc_data, mgc_data, "G3", evaluation, "causal", account_mode="frozen_research_v1", forecast_provider=provider, entry_policy=flt(), strategy_id=sid).run()
    return gc_data, mgc_data, a_flt, {"A_quiet": a_quiet, "A_unfiltered": a_all, "A_frozen": a_frozen, "B_quiet": b_quiet, "B_frozen": b_frozen}


def run(approved: str):
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
    out, evaluation, provider = inputs()
    gc_data, mgc_data, flt, e = arms(out, evaluation, provider)
    sp = batch.STRESS_PER_CONTRACT
    label = {s: ("quiet" if v.get("quiet") else "not_quiet" if "threshold" in v else v["skip"].lower()) for s, v in flt.log.items()}
    allby = {t["session"]: t for t in e["A_unfiltered"].trades}
    for t in e["A_quiet"].trades:
        u = allby.get(t["session"])
        if u is None or any(u[k] != t[k] for k in ("entry_time", "exit_time", "entry", "exit", "quantity")):
            raise SystemExit(f"⚠️ Part A quiet trade on {t['session']} differs from the unfiltered run")
    a_stress = [qa.fa.stress_r(t, sp) for t in e["A_quiet"].trades]
    prim = qa.primary(a_stress)
    p_rand = qa.random_day_p(a_stress, [qa.fa.stress_r(t, sp) for t in e["A_unfiltered"].trades])
    p_sep = qa.separation_p(a_stress, [qa.fa.stress_r(t, sp) for t in e["A_unfiltered"].trades if label.get(t["session"]) == "not_quiet"])
    a_base = float(np.mean([t["net_r"] for t in e["A_quiet"].trades])) if e["A_quiet"].trades else float("nan")
    a_verdict = "PROXY_" + qa.verdict(prim["n"], prim["p_one_sided"], p_rand, a_base, e["A_frozen"].account.status == "SURVIVED")
    b = e["B_quiet"]
    b_stress = [qa.fa.stress_r(t, sp) for t in b.trades]
    b_p = qa.fa.sign_flip_p(b_stress, seed=qa.SEED, draws=qa.PRIMARY_DRAWS) if b_stress else float("nan")
    b_class = "EXECUTION_CONSISTENT" if len(b.trades) >= qa.MIN_TRADES and b_stress and np.mean(b_stress) > 0 and b_p < 0.05 else "EXECUTION_NOT_ESTABLISHED"
    pa, pb = {t["session"]: t for t in e["A_quiet"].trades}, {t["session"]: t for t in b.trades}
    paired = sorted(pa.keys() & pb.keys())
    rej = Counter((d["session"][:4], d["disposition"]) for d in b.decisions if d["disposition"] not in ("FILLED",) and not str(d["disposition"]).startswith("ENTRY_FILTERED"))
    fronts = out["gc"][1].set_index("session").contract.str[2:]
    mgc_front = out["mgc"][1].set_index("session").contract.str[3:]
    month_mismatch = int(sum(1 for s in pb if s in mgc_front.index and fronts.get(s) != mgc_front[s]))
    result = {"trial": spec.TRIAL, "plan_sha256": events.digest(plan), "approved_run": approved,
              "part_A": {"label": LABEL_A, "verdict": a_verdict, "primary": prim, "random_day_p": p_rand, "separation_p": p_sep, "base_mean_r": a_base,
                         "frozen_account": {"status": e["A_frozen"].account.status, "breach": e["A_frozen"].account.breach, "trades": len(e["A_frozen"].trades),
                                            "net_usd": float(sum(t["net_pnl"] for t in e["A_frozen"].trades))},
                         "quiet": qa.describe(e["A_quiet"].trades, sp), "unfiltered": qa.describe(e["A_unfiltered"].trades, sp),
                         "not_quiet": qa.describe([t for t in e["A_unfiltered"].trades if label.get(t["session"]) == "not_quiet"], sp),
                         "labels": dict(Counter(label.values()))},
              "part_B": {"label": LABEL_B, "classification": b_class, "executed": len(b.trades), "mean_r_stress": float(np.mean(b_stress)) if b_stress else None,
                         "p_one_sided_stress": b_p, "describe": qa.describe(b.trades, sp),
                         "rejections_by_year": {f"{y}:{r}": n for (y, r), n in sorted(rej.items())},
                         "paired_with_A": {"sessions": len(paired), "mean_r_A_minus_B": float(np.mean([pa[s]["net_r"] - pb[s]["net_r"] for s in paired])) if paired else None},
                         "frozen_account": {"status": e["B_frozen"].account.status, "breach": e["B_frozen"].account.breach, "trades": len(e["B_frozen"].trades)},
                         "unseen_execution_minutes": b.unseen_execution_minutes, "contract_month_mismatch_sessions": month_mismatch},
              "evidence_chains": {k: v.chain for k, v in e.items()}, "registry_trials_at_run": sum(r["event_type"] == "experiment_registration" for r in registry.read_registry()),
              "run_at": datetime.now(timezone.utc).isoformat()}
    rows = [{"arm": k, **{f: t.get(f) for f in FIELDS}, "label": label.get(t["session"])} for k, v in e.items() for t in v.trades]
    pd.DataFrame(rows).to_csv(OUT / "trades.csv", index=False)
    write(OUT / "filter_log.json", flt.log)
    write(OUT / "results.json", result)
    registry.record_experiment_outcome(strategy_id=spec.TRIAL, plan_sha256=events.digest(plan), status="CONFIRMATORY_RESULT",
                                       outcome={"part_A_verdict": a_verdict, "n_A": prim["n"], "mean_r_stress_A": prim["mean_r"], "p_A": prim["p_one_sided"],
                                                "random_day_p": p_rand, "part_B": b_class, "n_B": len(b.trades), "results_sha256": sha(OUT / "results.json")},
                                       source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({"part_A": {k: result["part_A"][k] for k in ("verdict", "primary", "random_day_p", "separation_p", "base_mean_r", "frozen_account")},
                      "part_B": {k: result["part_B"][k] for k in ("classification", "executed", "mean_r_stress", "p_one_sided_stress", "paired_with_A", "frozen_account")}},
                     indent=1, default=str))


def verify():
    res = json.loads((OUT / "results.json").read_text())
    out, evaluation, provider = inputs()
    gc_data, mgc_data, flt, e = arms(out, evaluation, provider)
    fails = [(k, "chain") for k, v in e.items() if v.chain != res["evidence_chains"][k]]

    def bars(frame):
        et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
        return {(r.session, t.isoformat()): r for r, t in zip(frame.itertuples(), et)}
    gcb, mgb = bars(out["gc"][0]), bars(out["mgc"][0])
    for k in ("A_quiet", "A_unfiltered"):
        fails += vg.check_trades([{**t, "hypothesis": k} for t in e[k].trades], gcb)
    fails += vg.check_trades([{**t, "hypothesis": "B_quiet"} for t in e["B_quiet"].trades], mgb)
    saved = json.loads((OUT / "filter_log.json").read_text())
    for s, v in saved.items():
        q, f = flt.threshold(s), provider.forecasts.get(s)
        if "threshold" in v and (q is None or f is None or abs(q - v["threshold"]) > 1e-12 or (f["log_range"] <= q) != v["quiet"]):
            fails.append((s, "filter decision"))
    rng = np.random.default_rng(qa.SEED)
    cuts = sorted(set(rng.integers(10_000, gc_data.n - 1, size=3).tolist()))
    gcf, mgf = out["gc"][0], out["mgc"][0]
    mk = lambda: ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3)  # noqa: E731
    refA = rg.GoldReplayEngine(gc_data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=mk(), strategy_id=spec.TRIAL)
    refB = rd.DualStreamEngine(gc_data, mgc_data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=mk(), strategy_id=spec.TRIAL)
    done, bad = 0, []
    for cut in cuts:
        refA.step(cut - done); refB.step(cut - done); done = cut
        ts = int(gcf.ts_ns.iloc[cut])
        pA = rg.GoldReplayEngine(rg.GoldMinuteData(gcf.iloc[:cut]), "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=mk(), strategy_id=spec.TRIAL)
        pB = rd.DualStreamEngine(rg.GoldMinuteData(gcf.iloc[:cut]), rg.GoldMinuteData(mgf[mgf.ts_ns < ts]), "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1",
                                 forecast_provider=provider, entry_policy=mk(), strategy_id=spec.TRIAL)
        pA.step(cut); pB.step(cut)
        if pA.chain != refA.chain:
            bad.append(("A", cut))
        if pB.chain != refB.chain:
            bad.append(("B", cut))
    fails += bad
    report = {"verified": not fails, "failures": fails[:20], "prefix_cuts": cuts,
              "trades_checked": {"A_quiet": len(e["A_quiet"].trades), "A_unfiltered": len(e["A_unfiltered"].trades), "B_quiet": len(e["B_quiet"].trades)}}
    write(OUT / "verification.json", report)
    print("verified" if not fails else f"FAILED {fails[:5]}")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    for f in ("--plan", "--register", "--run", "--verify"):
        g.add_argument(f, action="store_true")
    ap.add_argument("--approved")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps(build_plan(), indent=1))
    elif a.register:
        register()
    elif a.run:
        if not a.approved:
            raise SystemExit("⚠️ The run needs the owner's go-ahead: --approved YYYY-MM-DD")
        run(a.approved)
    else:
        return verify()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
