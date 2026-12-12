#!/usr/bin/env python3
"""GOLD-G3-QUIET-SPEC-v1 runner: one confirmatory run on Databento MGC 2019-01-02..2024-10-31.

    .venv/bin/python scripts/gold/g3_quiet.py --plan
    .venv/bin/python scripts/gold/g3_quiet.py --register               # spec + trial; unlocks the 2018-2024 fetch
    .venv/bin/python scripts/gold/g3_quiet.py --run --approved DATE    # the single run, with the owner's go-ahead
    .venv/bin/python scripts/gold/g3_quiet.py --verify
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

import run_gold_sessions as batch  # noqa: E402  (STRESS_PER_CONTRACT only)
import verify_gold_replay as vg  # noqa: E402
from src.backtest.gold import entry_filters as ef, f1_provider as fp, g3q_analysis as qa, g3q_spec as spec, hist_calendar as hc, hist_specs as hs  # noqa: E402
from src.backtest.gold import registry_events as events, replay_gold as rg, session_engine as se  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
EVID = CR / "gold_mgc_hist_v1"
OUT = CR / "gold_g3_quiet_v1"
COEF = CR / "gold_f1_v1/coefficients.json"
ADMISSION = "GOLD-MGC-HIST-ADMISSION-v2-history"
SOURCES = ["scripts/gold/g3_quiet.py", "scripts/gold/admit_databento_mgc.py", "scripts/gold/databento_mgc.py", "src/backtest/gold/g3q_spec.py",
           "src/backtest/gold/g3q_analysis.py", "src/backtest/gold/f1s_analysis.py", "src/backtest/gold/entry_filters.py", "src/backtest/gold/f1_provider.py",
           "src/backtest/gold/f1_features.py", "src/backtest/gold/f1_eval.py", "src/backtest/gold/hist_calendar.py", "src/backtest/gold/hist_specs.py",
           "src/backtest/gold/replay_gold.py", "src/backtest/gold/session_hypotheses.py", "src/backtest/gold/session_engine.py",
           "src/backtest/gold/contracts.py", "src/backtest/gold/quality.py", "src/backtest/replay_engine.py", "scripts/gold/verify_gold_replay.py"]
FIELDS = ["session", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason", "quantity",
          "gross_pnl", "fees", "net_pnl", "initial_risk_usd", "net_r", "planned_risk_usd", "replay_mfe_points", "replay_mae_points"]


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def build_plan():
    return {"name": spec.NAME, "trial": spec.TRIAL, "spec_sha256": spec.spec_sha256(), "partition_plan_sha256": hs.plan_sha256(),
            "f1_coefficients_sha256": sha(COEF), "release_calendar": hc.RELEASE_VERSION, "release_capture_sha256": hc.RELEASE_CAPTURE_SHA256,
            "seed": qa.SEED, "draws": {"primary": qa.PRIMARY_DRAWS, "benchmarks": qa.BENCH_DRAWS, "bootstrap": qa.BOOT_DRAWS},
            "min_trades": qa.MIN_TRADES, "stress_per_contract": batch.STRESS_PER_CONTRACT, "filter": {"window": 120, "percentile": 100 / 3},
            "sources": {s: sha(ROOT / s) for s in SOURCES}, "broker_execution_enabled": False}


def register():
    if (OUT / "registration.json").exists() or any(r.get("strategy_id") == spec.TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    if spec.STATUS != "APPROVED":
        raise SystemExit("⚠️ The spec is not marked approved")
    events.require("research_decision", hs.NAME)
    events.require("research_decision", "GOLD-MGC-HIST-RECONCILIATION-v1")
    plan = build_plan()
    events.record("research_decision", spec.NAME, {"instrument": "MGC", **spec.SPEC, "spec_sha256": spec.spec_sha256(), "plan_sha256": events.digest(plan),
                                                    "approved": "owner, 2026-11-05 ('Approve the spec')"}, source="scripts/gold/g3_quiet.py")
    events.record("research_decision", hc.RELEASE_VERSION, {"instrument": "MGC", "employment_situation": hc.EMPLOYMENT_SITUATION, "cpi": hc.CPI,
                                                             "capture_sha256": hc.RELEASE_CAPTURE_SHA256, "read_on": "2026-11-05",
                                                             "method_check": "2025 dates parsed the same way equal f1_spec.ANNOUNCEMENT_DAYS"},
                  source="src/backtest/gold/hist_calendar.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(hypothesis="G3's frozen rules on F1-quiet days earn positive net R per trade after stress costs on unseen MGC 2019-01-02..2024-10-31 (confirmatory)",
                                 strategy_id=spec.TRIAL, spec_sha256=spec.spec_sha256(),
                                 parameters={"plan_sha256": events.digest(plan), "filter": "F1QuietDayFilter(window=120, percentile=33.3)",
                                             "decision": spec.SPEC["decision"], "min_trades": qa.MIN_TRADES},
                                 instrument="MGC", timeframe="5m signals, 1m execution, 08:20 ET forecast", partition="gold_mgc_hist_validation_2019_2024",
                                 status="REGISTERED_CONFIRMATORY", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {spec.NAME} and {spec.TRIAL}. The 2018-2024 fetch is now permitted; nothing run.")


def inputs():
    adm = events.require("dataset_admission", ADMISSION)["payload"]
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot differs from its admission")
    frame = pd.read_csv(snap)
    table = pd.read_csv(EVID / "admission_sessions_history_v2.csv")
    eligible = set(table[~table.roll_event & ~table.early_close].session)
    evaluation = sorted(s for s in eligible if hs.partition_of(s) == "validation")
    m = se.Market(frame, table[["session"]].copy())
    provider = fp.F1CausalProvider(m, json.loads(COEF.read_text()), hc.announcement_days(), eligible, sessions=sorted(eligible))
    return frame, table, evaluation, provider


def run_arms(frame, evaluation, provider):
    data = rg.GoldMinuteData(frame)
    flt = ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3)
    quiet = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider, entry_policy=flt).run()
    allg3 = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1").run()
    flt2 = ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3)
    frozen = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode="frozen_research_v1", forecast_provider=provider, entry_policy=flt2).run()
    return data, quiet, allg3, frozen, flt


def run(approved: str):
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, calendar or spec differs from the registered plan")
    frame, table, evaluation, provider = inputs()
    data, quiet, allg3, frozen, flt = run_arms(frame, evaluation, provider)
    sp = batch.STRESS_PER_CONTRACT
    label = {s: ("quiet" if v.get("quiet") else "not_quiet" if "threshold" in v else v["skip"].lower()) for s, v in flt.log.items()}
    all_by = {t["session"]: t for t in allg3.trades}
    q_trades = quiet.trades
    for t in q_trades:   # entries and sizing are identical in the ledger, so quiet trades must equal the unfiltered ones
        u = all_by.get(t["session"])
        if u is None or any(u[k] != t[k] for k in ("entry_time", "exit_time", "entry", "exit", "quantity")):
            raise SystemExit(f"⚠️ quiet trade on {t['session']} differs from the unfiltered run")
    not_quiet = [t for t in allg3.trades if label.get(t["session"]) == "not_quiet"]
    q_stress = [qa.fa.stress_r(t, sp) for t in q_trades]
    prim = qa.primary(q_stress)
    p_rand = qa.random_day_p(q_stress, [qa.fa.stress_r(t, sp) for t in allg3.trades])
    p_sep = qa.separation_p(q_stress, [qa.fa.stress_r(t, sp) for t in not_quiet])
    base_mean = float(np.mean([t["net_r"] for t in q_trades])) if q_trades else float("nan")
    survived = frozen.account.status == "SURVIVED"
    v = qa.verdict(prim["n"], prim["p_one_sided"], p_rand, base_mean, survived)
    result = {"trial": spec.TRIAL, "plan_sha256": events.digest(plan), "approved_run": approved, "verdict": v,
              "primary": prim, "random_day_p": p_rand, "separation_p": p_sep, "base_mean_r": base_mean,
              "frozen_account": {"status": frozen.account.status, "breach": frozen.account.breach, "trades": len(frozen.trades),
                                 "net_usd": float(sum(t["net_pnl"] for t in frozen.trades)), "max_drawdown_usd": qa.fa.max_drawdown([t["net_pnl"] for t in frozen.trades])},
              "quiet": qa.describe(q_trades, sp), "unfiltered": qa.describe(allg3.trades, sp), "not_quiet": qa.describe(not_quiet, sp),
              "sessions": {"evaluation": len(evaluation), "labels": dict(Counter(label.values())), "forecasts": len(provider.forecasts),
                           "provider_skips": dict(Counter(provider.skipped.values()))},
              "decisions": {"quiet": dict(Counter(d["disposition"] for d in quiet.decisions)), "unfiltered": dict(Counter(d["disposition"] for d in allg3.decisions))},
              "evidence_chains": {"quiet": quiet.chain, "unfiltered": allg3.chain, "frozen": frozen.chain},
              "registry_trials_at_run": sum(r["event_type"] == "experiment_registration" for r in registry.read_registry()),
              "run_at": datetime.now(timezone.utc).isoformat()}
    rows = [{"arm": a, **{f: t.get(f) for f in FIELDS}, "label": label.get(t["session"])} for a, e in (("quiet", quiet), ("unfiltered", allg3), ("frozen", frozen)) for t in e.trades]
    pd.DataFrame(rows).to_csv(OUT / "trades.csv", index=False)
    write(OUT / "filter_log.json", flt.log)
    write(OUT / "results.json", result)
    registry.record_experiment_outcome(strategy_id=spec.TRIAL, plan_sha256=events.digest(plan), status="CONFIRMATORY_RESULT",
                                       outcome={"market": "MGC", "verdict": v, "n_quiet": prim["n"], "mean_r_stress": prim["mean_r"], "p_primary": prim["p_one_sided"],
                                                "random_day_p": p_rand, "frozen_account": frozen.account.status, "results_sha256": sha(OUT / "results.json")},
                                       source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({k: result[k] for k in ("verdict", "primary", "random_day_p", "separation_p", "base_mean_r", "frozen_account")}, indent=1, default=str))


def verify():
    res = json.loads((OUT / "results.json").read_text())
    frame, table, evaluation, provider = inputs()
    data, quiet, allg3, frozen, flt = run_arms(frame, evaluation, provider)
    fails = []
    for name, e in (("quiet", quiet), ("unfiltered", allg3), ("frozen", frozen)):
        if e.chain != res["evidence_chains"][name]:
            fails.append((name, "chain differs from the recorded run"))
    et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
    bars = {(r.session, t.isoformat()): r for r, t in zip(frame.itertuples(), et)}
    for name, e in (("quiet", quiet), ("unfiltered", allg3)):
        fails += vg.check_trades([{**t, "hypothesis": name} for t in e.trades], bars)
    saved = json.loads((OUT / "filter_log.json").read_text())
    for s, v in saved.items():           # filter decisions recomputed from the provider table alone
        q = flt.threshold(s)
        f = provider.forecasts.get(s)
        if "threshold" in v and (q is None or f is None or abs(q - v["threshold"]) > 1e-12 or (f["log_range"] <= q) != v["quiet"]):
            fails.append((s, "filter decision"))
    rng = np.random.default_rng(qa.SEED)
    cuts, done, bad = sorted(set(rng.integers(10_000, data.n - 1, size=4).tolist())), 0, []
    ref = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider,
                              entry_policy=ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3))
    for cut in cuts:
        ref.step(cut - done); done = cut
        part = rg.GoldReplayEngine(rg.GoldMinuteData(frame.iloc[:cut]), "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", forecast_provider=provider,
                                   entry_policy=ef.F1QuietDayFilter(provider, window=120, percentile=100 / 3))
        part.step(cut)
        if part.chain != ref.chain:
            bad.append(cut)
    fails += [("prefix", c) for c in bad]
    tr = pd.read_csv(OUT / "trades.csv")
    if int((tr.arm == "quiet").sum()) != res["primary"]["n"]:
        fails.append(("trades.csv", "count"))
    report = {"verified": not fails, "failures": fails[:20], "prefix_cuts": cuts, "trades_checked": {"quiet": len(quiet.trades), "unfiltered": len(allg3.trades)}}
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
