#!/usr/bin/env python3
"""GOLD-F1S-EXITS Stage D: F1-scaled stops and targets vs G3's own exits on 2025 development data (exploratory gate).

Spec: src/backtest/gold/f1s_spec.py (GOLD-F1S-EXITS-SPEC-v1). Draft and rationale: docs/xauusd/F1S_EXITS_PREREGISTRATION_DRAFT.md.
Stage D is in-sample for F1 (fitted on 2025): it can only stop the experiment or let it proceed to the forward
confirmation (Stage C, registered separately). No validation data, no sealed holdout, no new data, no optimization.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/f1s_exits.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/f1s_exits.py --register
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/f1s_exits.py --run-d --approved YYYY-MM-DD   (owner's run authorization)
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/f1s_exits.py --verify-d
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

import run_gold_sessions as batch  # noqa: E402
import verify_gold_replay as vg  # noqa: E402
from src.backtest.gold import f1_provider as fp, f1s_analysis as fa, f1s_exits as fx, f1s_spec as spec, registry_events as events  # noqa: E402
from src.backtest.gold import release_calendar as rc, replay_gold as rg, session_engine as se, session_hypotheses as hy, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_f1s_exits_v1"
COEF = CR / "gold_f1_v1/coefficients.json"
FIELDS = ["session", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason", "quantity",
          "gross_pnl", "fees", "net_pnl", "initial_risk_usd", "net_r", "planned_risk_usd"]


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def inputs():
    adm, table, evaluation, excluded = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    if specs.partition_of(evaluation[0]) != "development" or specs.partition_of(evaluation[-1]) != "development":
        raise specs.SealedPartitionError("Stage D reads development sessions only")
    m = se.Market(frame, table)
    coef = json.loads(COEF.read_text())
    provider = fp.F1CausalProvider(m, coef, rc.announcement_days(), fp.calendar_eligible(table), sessions=evaluation)
    return adm, table, evaluation, excluded, frame, rg.GoldMinuteData(frame), provider


def build_plan():
    adm, _, evaluation, excluded = batch.load()
    srcs = [Path(__file__), Path(spec.__file__), Path(fa.__file__), Path(fx.__file__), Path(fp.__file__), Path(rc.__file__), Path(rg.__file__),
            ROOT / "src/backtest/gold/session_hypotheses.py", ROOT / "src/backtest/gold/session_engine.py", ROOT / "src/backtest/gold/f1_features.py",
            ROOT / "src/backtest/gold/f1_eval.py", ROOT / "src/backtest/replay_engine.py"]
    return {"name": spec.NAME, "trial": spec.TRIAL_D, "spec_sha256": spec.spec_sha256(), "k": spec.K, "stage": "D (development 2025, exploratory gate)",
            "snapshot_sha256": adm["snapshot_sha256"], "evaluation_sessions": len(evaluation), "evaluation_sha256": events.digest(evaluation),
            "excluded_sessions": excluded, "f1_coefficients_sha256": sha(COEF), "release_calendar": rc.VERSION.replace("-DRAFT", ""),
            "stress_per_contract": batch.STRESS_PER_CONTRACT, "seed": fa.SEED, "permutations": fa.PERMUTATIONS, "bootstraps": fa.BOOTSTRAPS,
            "sources": {str(p.relative_to(ROOT)): sha(p) for p in srcs}, "broker_execution_enabled": False, "api_spend_usd": 0}


def register():
    if OUT.exists() or any(r.get("strategy_id") == spec.TRIAL_D for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    events.require("research_decision", "GOLD-SESSIONS-V1-CAUSAL-COVERAGE-FINDINGS-1")
    plan = build_plan()
    events.record("research_decision", spec.NAME, {"instrument": "MGC", **spec.SPEC, "spec_sha256": spec.spec_sha256(), "plan_sha256": events.digest(plan)},
                  source="scripts/gold/f1s_exits.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(hypothesis="F1-scaled stops and targets give higher net R per trade than G3's own exits on the same entries, at matched average risk (Stage D: development 2025, in-sample for F1, exploratory gate)",
                                 strategy_id=spec.TRIAL_D, spec_sha256=spec.spec_sha256(),
                                 parameters={"plan_sha256": events.digest(plan), "k": spec.K, "arms": ["O: G3 exits", "V: F1-scaled exits"],
                                             "gate": spec.SPEC["stage_d"]["gate"], "accounting": spec.SPEC["accounting"]},
                                 instrument="MGC", timeframe="5m signals, 1m execution, 08:20 ET forecast", partition=batch.PARTITION,
                                 status="REGISTERED_EXPLORATORY_BATCH", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {spec.TRIAL_D} (k = {spec.K}). Nothing run.")


def missing_inside(data, t):
    lo = data.iso_et.index(t["entry_time"], data.session_start[t["session"]])
    hi = data.iso_et.index(t["exit_time"], lo)
    return sum(data.gaps.get(i, 0) for i in range(lo + 1, hi + 1))


def run_d(approved: str):
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results_stage_d.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
    if not any(r.get("strategy_id") == spec.TRIAL_D for r in registry.read_registry()):
        raise SystemExit("⚠️ Not registered")
    adm, table, evaluation, _, frame, data, provider = inputs()
    geo = fa.signal_geometry(data, "G3", evaluation)
    k, _ = fa.k_from(geo, provider)
    if k != spec.K:
        raise SystemExit(f"⚠️ k recomputes to {k}, not the frozen {spec.K}")
    arms = {}
    for mode in ("fixed_risk_ledger_v1", "frozen_research_v1"):
        for arm in ("O", "V"):
            eng, rules = fa.run_arm(data, evaluation, arm, provider, spec.K, mode)
            arms[(arm, mode)] = (eng, rules)
    fsess = set(provider.forecasts)
    led_o, led_v = arms[("O", "fixed_risk_ledger_v1")][0], arms[("V", "fixed_risk_ledger_v1")][0]
    p = fa.paired(led_o.trades, led_v.trades, fsess, batch.STRESS_PER_CONTRACT)
    gate = fa.stage_d_gate(p)
    fhat = {s: provider.forecasts[s]["expected_range"] for s in p["sessions"]}
    o, v = {t["session"]: t for t in led_o.trades}, {t["session"]: t for t in led_v.trades}
    terc = np.percentile(list(fhat.values()), [100 / 3, 200 / 3]) if fhat else [0, 0]
    by_t, by_ann = {}, {}
    for s in p["sessions"]:
        key = "low" if fhat[s] <= terc[0] else "mid" if fhat[s] <= terc[1] else "high"
        by_t.setdefault(key, []).append(v[s]["net_r"] - o[s]["net_r"])
        by_ann.setdefault(str(provider.forecasts[s]["ann"]), []).append(v[s]["net_r"] - o[s]["net_r"])
    frozen = {}
    for arm in ("O", "V"):
        eng, _ = arms[(arm, "frozen_research_v1")]
        nets = [t["net_pnl"] for t in eng.trades]
        frozen[arm] = {"trades": len(nets), "net_usd": float(sum(nets)), "max_drawdown_usd": fa.max_drawdown(nets),
                       "account": [eng.account.status, eng.account.breach]}
    v_rules = arms[("V", "fixed_risk_ledger_v1")][1]
    result = {"trial": spec.TRIAL_D, "plan_sha256": events.digest(plan), "approved_run": approved, "label": "EXPLORATORY: IN-SAMPLE FOR F1 (fitted on 2025)",
              "k": spec.K, "signals": len(geo), "sessions_with_forecast": len(fsess & set(evaluation)),
              "ledger_trades": {"O": len(led_o.trades), "V": len(led_v.trades)}, "paired": p, "gate": gate,
              "descriptive": {"by_f_hat_tercile": {k_: {"n": len(x), "mean_diff_r": float(np.mean(x))} for k_, x in by_t.items()},
                              "by_release_day": {k_: {"n": len(x), "mean_diff_r": float(np.mean(x))} for k_, x in by_ann.items()},
                              "v_fallback_sessions": sorted(v_rules.fallback),
                              "trades_across_missing_minutes": {"O": sum(missing_inside(data, t) > 0 for t in led_o.trades),
                                                                "V": sum(missing_inside(data, t) > 0 for t in led_v.trades)}},
              "frozen_account": frozen,
              "decisions": {f"{a}_{m}": dict(Counter(d["disposition"] for d in e.decisions)) for (a, m), (e, _) in arms.items()},
              "evidence_chains": {f"{a}_{m}": e.chain for (a, m), (e, _) in arms.items()},
              "registry_trials_at_run": sum(r["event_type"] == "experiment_registration" for r in registry.read_registry()),
              "run_at": datetime.now(timezone.utc).isoformat()}
    rows = [{"arm": a, "account_mode": m, **{f: t.get(f) for f in FIELDS}} for (a, m), (e, _) in arms.items() for t in e.trades]
    pd.DataFrame(rows).to_csv(OUT / "trades_stage_d.csv", index=False)
    write(OUT / "results_stage_d.json", result)
    registry.record_experiment_outcome(strategy_id=spec.TRIAL_D, plan_sha256=events.digest(plan), status="EXPLORATORY_DEVELOPMENT_RESULT",
                                       outcome={"market": "MGC", "gate": gate, "n_paired": p["n_paired"], "mean_diff_r": p["primary"]["mean_diff_r"],
                                                "mean_diff_r_stress": p["stress"]["mean_diff_r"], "results_sha256": sha(OUT / "results_stage_d.json")},
                                       source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({"gate": gate, "n_paired": p["n_paired"], "primary": p["primary"], "stress": p["stress"],
                      "drawdown_r": {"O": p["arm_O"]["base"]["max_drawdown_r"], "V": p["arm_V"]["base"]["max_drawdown_r"]},
                      "mean_r": {"O": p["arm_O"]["base"]["mean_r"], "V": p["arm_V"]["base"]["mean_r"]}, "frozen_account": frozen}, indent=1, default=str))


def verify_d():
    res = json.loads((OUT / "results_stage_d.json").read_text())
    adm, table, evaluation, excluded, frame, data, provider = inputs()
    et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
    bars = {(r.session, t.isoformat()): r for r, t in zip(frame.itertuples(), et)}
    fails, report = [], {}
    for arm in ("O", "V"):
        eng, rules = fa.run_arm(data, evaluation, arm, provider, spec.K, "fixed_risk_ledger_v1")
        again, _ = fa.run_arm(data, evaluation, arm, provider, spec.K, "fixed_risk_ledger_v1")
        if eng.chain != res["evidence_chains"][f"{arm}_fixed_risk_ledger_v1"] or again.chain != eng.chain:
            fails.append((arm, "chain differs or non-deterministic"))
        f = vg.check_trades([{**t, "hypothesis": arm} for t in eng.trades], bars)
        fails += f
        if arm == "V":
            for t in eng.trades:
                if t["session"] in rules.applied:
                    dist, got = rules.applied[t["session"]], t["direction"] * (t["entry"] - t["initial_stop"])
                    if not (dist - 1e-9 <= got < dist + se.TICK + 1e-9):
                        fails.append(("V", t["session"], "stop distance"))
        report[arm] = {"trades": len(eng.trades), "trade_check_failures": f[:10]}
    rng = np.random.default_rng(fa.SEED)
    cuts = sorted(set(rng.integers(1000, data.n - 1, size=4).tolist()))
    done, bad = 0, []
    rules = fx.ForecastScaledExits(hy.G3, provider, spec.K)
    ref = rg.GoldReplayEngine(data, "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", rules=rules, strategy_id=rules.ID)
    for cut in cuts:
        ref.step(cut - done); done = cut
        r2 = fx.ForecastScaledExits(hy.G3, provider, spec.K)
        part = rg.GoldReplayEngine(rg.GoldMinuteData(frame.iloc[:cut]), "G3", evaluation, "causal", account_mode="fixed_risk_ledger_v1", rules=r2, strategy_id=r2.ID)
        part.step(cut)
        if part.chain != ref.chain:
            bad.append(cut)
    report["prefix_audit_V"] = {"cuts": len(cuts), "disagreements": bad}
    fails += [("V", "prefix", c) for c in bad]
    saved = pd.read_csv(OUT / "trades_stage_d.csv")
    for arm in ("O", "V"):
        n = int(((saved.arm == arm) & (saved.account_mode == "fixed_risk_ledger_v1")).sum())
        if n != res["ledger_trades"][arm]:
            fails.append((arm, "saved trade file disagrees"))
    report["verified"], report["failures"] = not fails, fails[:20]
    write(OUT / "verification_stage_d.json", report)
    print("verified" if not fails else f"FAILED {fails[:5]}")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--register", action="store_true")
    g.add_argument("--run-d", action="store_true")
    g.add_argument("--verify-d", action="store_true")
    ap.add_argument("--approved", help="date of the owner's authorization to run Stage D")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps(build_plan(), indent=1, default=str))
    elif a.register:
        register()
    elif a.run_d:
        if not a.approved:
            raise SystemExit("⚠️ Stage D runs only with the owner's authorization: --approved YYYY-MM-DD")
        run_d(a.approved)
    else:
        return verify_d()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
