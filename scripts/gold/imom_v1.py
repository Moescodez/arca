#!/usr/bin/env python3
"""GOLD-IMOM-SPEC-v1 runner: COMEX settlement momentum, GC signal, MGC execution, 2019-01-02..2024-10-31.

    .venv/bin/python scripts/gold/imom_v1.py --plan
    .venv/bin/python scripts/gold/imom_v1.py --register              # spec decision + trial; reads no bars
    .venv/bin/python scripts/gold/imom_v1.py --run --approved DATE   # the single run, with the owner's go-ahead
    .venv/bin/python scripts/gold/imom_v1.py --verify

Stage R (2019-2020) replicates the paper's gross slope; Stage P (2021-01-04..2024-10-31) is the confirmatory test on
Part B (GC signal, MGC fills). Part A (GC fills, MGC costs) is the GC proxy. The 2026 partitions are never read.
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
from src.backtest.gold import f1s_analysis as fa, hist_specs as hs, imom_analysis as ia, imom_rules as ir, imom_spec as spec  # noqa: E402
from src.backtest.gold import registry_events as events, replay_gold as rg  # noqa: E402
from src.backtest.gold.session_engine import TICK  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_imom_v1"
GC_ADM, MGC_ADM = "GOLD-GC-HIST-ADMISSION-v1-history", "GOLD-MGC-HIST-ADMISSION-v2-history"
GC_TABLE, MGC_TABLE = CR / "gold_gc_hist_v1/admission_sessions_history_v1.csv", CR / "gold_mgc_hist_v1/admission_sessions_history_v2.csv"
FRAME_START = "2018-12-03"      # warm-up minutes kept only so the first evaluation session has its 13:29 ET reference
PRIOR_DISPOSITION = "TF-GOLD-G3-QUIET-GC-PROXY-v1"
SOURCES = ["scripts/gold/imom_v1.py", "src/backtest/gold/imom_spec.py", "src/backtest/gold/imom_rules.py", "src/backtest/gold/imom_analysis.py",
           "src/backtest/gold/replay_dual.py", "src/backtest/gold/replay_gold.py", "src/backtest/gold/session_engine.py",
           "src/backtest/gold/hist_calendar.py", "src/backtest/gold/hist_specs.py", "src/backtest/gold/f1s_analysis.py", "src/backtest/gold/specs.py",
           "src/backtest/gold/contracts.py", "src/backtest/replay_engine.py", "scripts/gold/admit_databento_gc.py", "scripts/gold/admit_databento_mgc.py",
           "scripts/gold/run_gold_sessions.py", "scripts/gold/verify_gold_replay.py"]
IMPLEMENTATION_NOTES = {
    "engine": "gold_imom_v1 = ImomEngine(DualStreamEngine): fixed one-contract sizing, entry order expiring 13:05 ET, time exit 13:30 ET; "
              "Part A uses the same engine with GC as both streams and the liquidity cap off",
    "no_target": "The engine requires a target; an unreachable sentinel 50% from entry is used. Any TARGET exit fails verification",
    "eligible": "Eligible = GC admission sessions in the validation partition and inside a stage, not roll_event and not early_close "
                "(early_close is the holiday-rule flag). Executability = Part B fills / eligible Stage P sessions",
    "eta": "eta_gross = sign(r_ROD) x (close 13:29 / close 12:59 - 1) on GC; sessions without a signal or a 13:29 minute are left out and counted",
    "regression": "Stage R and S1 slopes use sessions with r_ROD (zero included) and r_LH; one-sided p from the Newey-West t, normal approximation",
    "raw_move": "Direction gate and S7/S8 use the price move before slippage: exit + d x tick minus (entry - d x tick); STOP_GAP exits use the open",
    "verdict_eta": "GROSS_EFFECT_NOT_ECONOMIC uses the unadjusted one-sided sign-flip p of eta_gross on Part B executed Stage P sessions",
    "strong_t": "STRONG uses the plain t = mean / (sd / sqrt(n)) of the primary series",
    "frame": f"Minutes from sessions on or after {FRAME_START} only (memory); no evaluation before 2019-01-02",
}
LABEL_A = "GC PROXY: GC fills with MGC costs; not an MGC execution"
LABEL_B = "MGC EXECUTION: simulated historical MGC fills on GC signals"
FIELDS = ["session", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason", "quantity",
          "gross_pnl", "fees", "net_pnl", "initial_risk_usd", "net_r", "planned_risk_usd", "replay_mfe_points", "replay_mae_points"]


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def build_plan():
    return {"name": spec.NAME, "trial": spec.TRIAL, "spec_sha256": spec.spec_sha256(), "draft_spec_sha256": spec.DRAFT_SHA256,
            "gc_admission": events.require("dataset_admission", GC_ADM)["payload"]["snapshot_sha256"],
            "mgc_admission": events.require("dataset_admission", MGC_ADM)["payload"]["snapshot_sha256"],
            "tables": {"gc": sha(GC_TABLE), "mgc": sha(MGC_TABLE)}, "stages": spec.STAGES, "stage_R_split": spec.STAGE_R_SPLIT,
            "strict_post_online": spec.STRICT_POST_ONLINE, "seed": spec.SEED, "draws": {"sign_flip": spec.SIGN_FLIP_DRAWS, "bootstrap": spec.BOOTSTRAP_DRAWS},
            "newey_west_lags": spec.NEWEY_WEST_LAGS, "minimums": spec.MIN_SESSIONS, "min_executability": spec.MIN_EXECUTABILITY,
            "stop_fraction": spec.STOP_FRACTION, "entry_order_end_et": spec.ENTRY_ORDER_END_ET, "stress_per_contract": batch.STRESS_PER_CONTRACT,
            "model": ir.MODEL, "implementation_notes": IMPLEMENTATION_NOTES, "sources": {s: sha(ROOT / s) for s in SOURCES},
            "broker_execution_enabled": False}


def register():
    if (OUT / "registration.json").exists() or any(r.get("strategy_id") == spec.TRIAL for r in registry.read_registry()):
        raise SystemExit("⚠️ Already registered. Nothing repeated.")
    if spec.STATUS != "APPROVED":
        raise SystemExit("⚠️ The spec is not marked approved")
    if not any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == PRIOR_DISPOSITION for r in registry.read_registry()):
        raise SystemExit("⚠️ G3-QUIET v2's outcome is missing from the registry; nothing registered")
    plan = build_plan()
    events.record("research_decision", spec.NAME, {"instrument": "GC signal, MGC execution", **spec.SPEC, "source_paper": spec.SOURCE,
                                                    "spec_sha256": spec.spec_sha256(), "draft_spec_sha256": spec.DRAFT_SHA256,
                                                    "plan_sha256": events.digest(plan), "approved": spec.APPROVAL}, source="scripts/gold/imom_v1.py")
    write(OUT / "registration.json", plan)
    (OUT / "registration.sha256").write_text(sha(OUT / "registration.json") + "\n")
    registry.register_experiment(
        hypothesis="Trading MGC 13:00-13:30 ET in the direction of GC's return from the prior session's 13:29 ET close to 12:59 ET earns a positive "
                   "mean net return per contract under stress costs on unseen 2021-01-04..2024-10-31 (Stage P); Stage R replicates the gross "
                   "slope on 2019-2020 (Baltussen et al. 2021)",
        strategy_id=spec.TRIAL, spec_sha256=spec.spec_sha256(),
        parameters={"plan_sha256": events.digest(plan), "stage_P_verdicts": spec.SPEC["stage_P"]["verdicts"],
                    "stage_R_verdicts": spec.SPEC["stage_R"]["verdicts"], "minimums": spec.MIN_SESSIONS},
        instrument="MGC", timeframe="1m: GC signal at 13:00 ET, MGC execution 13:00-13:30 ET", partition="gold_hist_validation_2019_2024",
        status="REGISTERED_CONFIRMATORY", timestamp=datetime.now(timezone.utc).isoformat(), source=str(OUT.relative_to(ROOT)))
    print(f"✅ Registered {spec.NAME} and {spec.TRIAL}. Nothing run; no bar read.")


# --- run ----------------------------------------------------------------------------------------------------------------
def inputs():
    out = {}
    for key, name, table_path in (("gc", GC_ADM, GC_TABLE), ("mgc", MGC_ADM, MGC_TABLE)):
        adm = events.require("dataset_admission", name)["payload"]
        snap = ROOT / adm["snapshot"]
        if sha(snap) != adm["snapshot_sha256"]:
            raise SystemExit(f"⚠️ {key} snapshot differs from its admission")
        frame = pd.read_csv(snap)
        frame = frame[frame.session.astype(str) >= FRAME_START].reset_index(drop=True)
        if (frame.session.astype(str) >= "2026-01-01").any():
            raise SystemExit("⚠️ 2026 minutes present; refused")
        out[key] = (frame, pd.read_csv(table_path))
    gct = out["gc"][1]
    ok = gct[~gct.roll_event.astype(bool) & ~gct.early_close.astype(bool)].session.astype(str)
    evaluation = sorted(s for s in ok if hs.partition_of(s) == "validation" and any(a <= s <= b for a, b in spec.STAGES.values()))
    return out, evaluation


def engines(out, evaluation):
    gc, mgc = rg.GoldMinuteData(out["gc"][0]), rg.GoldMinuteData(out["mgc"][0])
    e = {"A_proxy": ir.ImomEngine(gc, gc, evaluation, "fixed_risk_ledger_v1", liquidity_cap=False).run(),
         "B_mgc": ir.ImomEngine(gc, mgc, evaluation, "fixed_risk_ledger_v1", liquidity_cap=True).run(),
         "B_frozen": ir.ImomEngine(gc, mgc, evaluation, "frozen_research_v1", liquidity_cap=True).run()}
    return gc, mgc, e


def in_stage(s, stage):
    a, b = spec.STAGES[stage] if stage in spec.STAGES else stage
    return a <= s <= b


def raw_move(t):
    d = t["direction"]
    entry_raw = t["entry"] - d * TICK
    exit_raw = t["exit"] if t["exit_reason"] == "STOP_GAP" else t["exit"] + d * TICK
    return exit_raw - entry_raw


def exit_volume(data, sessions):
    vol = Counter()
    for i in range(data.n):
        if 13 * 60 + 25 <= data.minute[i] < 13 * 60 + 30 and data.session[i] in sessions:
            vol[data.session[i]] += data.volume[i]
    return vol


def analyse(out, evaluation, gc, mgc, e):
    sp = batch.STRESS_PER_CONTRACT
    log = e["A_proxy"].strategy.log
    rule = ir.ImomRule()
    off_gc, off_mgc = ir.r_rod_offline(gc, rule), ir.r_rod_offline(mgc, rule)
    r_lh = {s: off_gc[s]["c1329"] / off_gc[s]["c1259"] - 1 for s in evaluation if "c1329" in off_gc.get(s, {}) and "c1259" in off_gc.get(s, {})}
    r_rod = {s: v["r_rod"] for s, v in log.items() if "r_rod" in v}
    eta = {s: (1 if r_rod[s] > 0 else -1) * r_lh[s] for s in r_rod if r_rod[s] != 0 and s in r_lh}
    trades = {k: {t["session"]: t for t in v.trades} for k, v in e.items()}
    stress = {k: {s: t["net_pnl"] - sp * t["quantity"] for s, t in v.items()} for k, v in trades.items()}
    reasons = Counter((s[:4], v["reason"]) for s, v in log.items())
    rej = Counter((d["session"][:4], d["disposition"]) for d in e["B_mgc"].decisions if d["disposition"] != "FILLED")

    def reg(sessions):
        ss = [s for s in sessions if s in r_rod and s in r_lh]
        return ia.newey_west_slope([r_lh[s] for s in ss], [r_rod[s] for s in ss])

    def series(d, sessions):
        ss = [s for s in sorted(d) if s in sessions]
        return ss, [d[s] for s in ss]

    R = [s for s in evaluation if in_stage(s, "R_replication")]
    P = [s for s in evaluation if in_stage(s, "P_post_publication")]
    reg_R = reg(R)
    eta_R = [eta[s] for s in R if s in eta]
    stage_r = {"eligible": len(R), "regression": reg_R, "verdict": ia.stage_r_verdict(reg_R["n"], reg_R["b"], reg_R["p_one_sided"]),
               "paper": {"b": 1.09, "t": 2.95, "r2": 0.0025},
               "sub_windows": {k: reg([s for s in R if a <= s <= b]) for k, (a, b) in spec.STAGE_R_SPLIT.items()},
               "eta_gross": {"n": len(eta_R), "mean": float(np.mean(eta_R)) if eta_R else None,
                             "p_one_sided": fa.sign_flip_p(eta_R, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS) if eta_R else None},
               "information_only": {k: ia.describe(*series(stress[k], set(R))[::-1]) for k in ("A_proxy", "B_mgc")}}
    Pset = set(P)
    ssB, xB = series(stress["B_mgc"], Pset)
    prim = ia.primary(xB)
    base_B = [trades["B_mgc"][s]["net_pnl"] for s in ssB]
    _, xA = series(stress["A_proxy"], Pset)
    ac1 = ia.lag1_autocorrelation(xB)
    bound = 2 / np.sqrt(len(xB)) if xB else float("nan")
    assumption = {"lag1": ac1, "bound": bound, "within_bounds": bool(abs(ac1) <= bound) if xB else True}
    if not assumption["within_bounds"]:
        assumption["newey_west_p"] = ia.newey_west_mean(xB)["p_one_sided"]
    conc = ia.concentration_gate({s: stress["B_mgc"][s] for s in ssB})
    moves = {s: raw_move(trades["B_mgc"][s]) for s in ssB}
    direction = ia.direction_gate(moves, {s: trades["B_mgc"][s]["direction"] for s in ssB})
    eta_exec = [eta[s] for s in ssB if s in eta]
    eta_exec_p = fa.sign_flip_p(eta_exec, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS) if eta_exec else 1.0
    frozen_breached = e["B_frozen"].account.status != "SURVIVED"
    verdict = ia.stage_p_verdict(executed=len(ssB), eligible=len(P), prim=prim, base_mean=float(np.mean(base_B)) if base_B else float("nan"),
                                 proxy_stress_mean=float(np.mean(xA)) if xA else float("nan"), concentration=conc, direction=direction,
                                 frozen_breached=frozen_breached, assumption=assumption, eta_p=eta_exec_p)
    # secondaries
    s1 = reg(P)
    eta_P = [eta[s] for s in P if s in eta]
    s2 = {"n": len(eta_P), "mean": float(np.mean(eta_P)) if eta_P else None,
          "p_one_sided": fa.sign_flip_p(eta_P, seed=spec.SEED, draws=spec.SIGN_FLIP_DRAWS) if eta_P else None}
    strict = [v for s, v in zip(ssB, xB) if in_stage(s, spec.STRICT_POST_ONLINE)]
    s3 = ia.primary(strict)
    holm = ia.holm({"S1": s1["p_one_sided"], "S2": s2["p_one_sided"] if s2["p_one_sided"] is not None else float("nan"),
                    "S3": s3.get("p_one_sided", float("nan"))})
    both = sorted(trades["A_proxy"].keys() & trades["B_mgc"].keys() & Pset)
    gross_usd = [moves[s] * trades["B_mgc"][s]["direction"] * 10.0 for s in ssB]
    breakeven = {"mean_gross_before_costs_usd": float(np.mean(gross_usd)) if gross_usd else None,
                 "ci95": fa.bootstrap_ci(gross_usd, seed=spec.SEED, draws=spec.BOOTSTRAP_DRAWS) if gross_usd else None,
                 "note": "The round-trip cost per contract (fee plus slippage) at which the mean net is zero; compare $3.92 base, $6.50 stress"}
    signed = [trades["B_mgc"][s]["direction"] * moves[s] for s in ssB]
    agree = [s for s in P if "r_rod" in off_gc.get(s, {}) and "r_rod" in off_mgc.get(s, {})]
    fronts = out["gc"][1].set_index("session").contract.str[2:]
    mgc_front = out["mgc"][1].set_index("session").contract.str[3:]
    ex_vol = exit_volume(mgc, set(ssB))
    secondary = {
        "S1_slope_P": s1, "S2_eta_gross_P": s2, "S3_strict_post_online": s3, "holm_S1_S3": holm,
        "S4_proxy_minus_mgc": {"sessions": len(both), "mean_stress_usd": float(np.mean([stress["A_proxy"][s] - stress["B_mgc"][s] for s in both])) if both else None},
        "S5_pooled_2019_2024": {k: ia.describe(*series(stress[k], set(evaluation))[::-1]) for k in ("A_proxy", "B_mgc")},
        "S6_by_year_P": ia.describe(xB, ssB), "S7_break_even_cost": breakeven,
        "S8_payoff_points": {"quantiles": {q: float(np.percentile(signed, q)) for q in (1, 5, 25, 50, 75, 95, 99)} if signed else None,
                             "exit_reasons": dict(Counter(trades["B_mgc"][s]["exit_reason"] for s in ssB))},
        "S9_gc_mgc_sign_agreement": {"sessions": len(agree), "agree": int(sum(np.sign(off_gc[s]["r_rod"]) == np.sign(off_mgc[s]["r_rod"]) for s in agree))},
        "S10_execution": {"rejections_by_year": {f"{y}:{r}": n for (y, r), n in sorted(rej.items())},
                          "signal_reasons_by_year": {f"{y}:{r}": n for (y, r), n in sorted(reasons.items())},
                          "entry_minutes": dict(Counter(trades["B_mgc"][s]["entry_time"][11:16] for s in ssB)),
                          "exit_minutes": dict(Counter(trades["B_mgc"][s]["exit_time"][11:16] for s in ssB)),
                          "exit_window_volume_quantiles": {q: float(np.percentile([ex_vol[s] for s in ssB], q)) for q in (5, 25, 50)} if ssB else None,
                          "contract_month_mismatch_sessions": int(sum(1 for s in ssB if s in mgc_front.index and fronts.get(s) != mgc_front[s])),
                          "unseen_execution_minutes": e["B_mgc"].unseen_execution_minutes}}
    stage_p = {"eligible": len(P), "primary": prim, "base_mean_usd": float(np.mean(base_B)) if base_B else None,
               "proxy_stress_mean_usd": float(np.mean(xA)) if xA else None, "assumption": assumption, "concentration": conc, "direction": direction,
               "eta_gross_executed_p": eta_exec_p,
               "frozen_account": {"status": e["B_frozen"].account.status, "breach": e["B_frozen"].account.breach, "trades": len(e["B_frozen"].trades),
                                  "net_usd": float(sum(t["net_pnl"] for t in e["B_frozen"].trades))},
               **verdict}
    return {"stage_R": stage_r, "stage_P": stage_p, "secondary": secondary, "labels": {"A": LABEL_A, "B": LABEL_B}}


def run(approved: str):
    plan = json.loads((OUT / "registration.json").read_text())
    if sha(OUT / "registration.json") != (OUT / "registration.sha256").read_text().strip() or (OUT / "results.json").exists():
        raise SystemExit("⚠️ Registration changed or results exist. Not repeated.")
    if build_plan() != plan:
        raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
    out, evaluation = inputs()
    gc, mgc, e = engines(out, evaluation)
    res = analyse(out, evaluation, gc, mgc, e)
    result = {"trial": spec.TRIAL, "plan_sha256": events.digest(plan), "approved_run": approved, **res,
              "evidence_chains": {k: v.chain for k, v in e.items()},
              "registry_trials_at_run": sum(r["event_type"] == "experiment_registration" for r in registry.read_registry()),
              "run_at": datetime.now(timezone.utc).isoformat()}
    rows = [{"arm": k, **{f: t.get(f) for f in FIELDS}} for k, v in e.items() for t in v.trades]
    pd.DataFrame(rows).to_csv(OUT / "trades.csv", index=False)
    write(OUT / "session_log.json", e["A_proxy"].strategy.log)
    write(OUT / "results.json", result)
    p = res["stage_P"]
    registry.record_experiment_outcome(strategy_id=spec.TRIAL, plan_sha256=events.digest(plan), status="CONFIRMATORY_RESULT",
                                       outcome={"stage_P_verdict": p["verdict"], "strong": p["strong"], "executed": p["executed"],
                                                "mean_stress_usd": p["primary"].get("mean_usd"), "p_one_sided": p["primary"].get("p_one_sided"),
                                                "stage_R_verdict": res["stage_R"]["verdict"], "results_sha256": sha(OUT / "results.json")},
                                       source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({"stage_R": {k: res["stage_R"][k] for k in ("verdict", "regression", "eta_gross")},
                      "stage_P": {k: p[k] for k in ("verdict", "strong", "gates", "executability", "primary", "base_mean_usd", "frozen_account")}},
                     indent=1, default=str))


def verify():
    res = json.loads((OUT / "results.json").read_text())
    out, evaluation = inputs()
    gc, mgc, e = engines(out, evaluation)
    fails = [(k, "chain") for k, v in e.items() if v.chain != res["evidence_chains"][k]]

    def bars(frame):
        et = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
        return {(r.session, t.isoformat()): r for r, t in zip(frame.itertuples(), et)}
    gcb, mgb = bars(out["gc"][0]), bars(out["mgc"][0])
    fails += vg.check_trades([{**t, "hypothesis": "A_proxy"} for t in e["A_proxy"].trades], gcb)
    fails += vg.check_trades([{**t, "hypothesis": "B_mgc"} for t in e["B_mgc"].trades], mgb)
    for k, v in e.items():
        for t in v.trades:
            if t["quantity"] != 1 or t["exit_reason"] == "TARGET" or not ("13:00" <= t["entry_time"][11:16] < spec.ENTRY_ORDER_END_ET) \
                    or t["exit_time"][11:16] > "13:29":
                fails.append((k, t["session"], "rule"))
    off = ir.r_rod_offline(gc, ir.ImomRule())
    for s, v in e["A_proxy"].strategy.log.items():
        if "r_rod" in v and abs(off.get(s, {}).get("r_rod", float("nan")) - v["r_rod"]) > 1e-12:
            fails.append((s, "r_rod recomputation"))
    rng = np.random.default_rng(spec.SEED)
    cuts = sorted(set(rng.integers(10_000, gc.n - 1, size=3).tolist()))
    gcf, mgf = out["gc"][0], out["mgc"][0]
    refA = ir.ImomEngine(gc, gc, evaluation, "fixed_risk_ledger_v1", liquidity_cap=False)
    refB = ir.ImomEngine(gc, mgc, evaluation, "fixed_risk_ledger_v1", liquidity_cap=True)
    done = 0
    for cut in cuts:
        refA.step(cut - done); refB.step(cut - done); done = cut
        ts = int(gcf.ts_ns.iloc[cut])
        g = rg.GoldMinuteData(gcf.iloc[:cut])
        pA = ir.ImomEngine(g, g, evaluation, "fixed_risk_ledger_v1", liquidity_cap=False)
        pB = ir.ImomEngine(g, rg.GoldMinuteData(mgf[mgf.ts_ns < ts]), evaluation, "fixed_risk_ledger_v1", liquidity_cap=True)
        pA.step(cut); pB.step(cut)
        if pA.chain != refA.chain:
            fails.append(("A", cut, "prefix"))
        if pB.chain != refB.chain:
            fails.append(("B", cut, "prefix"))
    report = {"verified": not fails, "failures": fails[:20], "prefix_cuts": cuts,
              "trades_checked": {k: len(v.trades) for k, v in e.items()}}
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
