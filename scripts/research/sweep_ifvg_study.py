#!/usr/bin/env python3
"""MNQ-SWEEP-IFVG-v1 (owner one-study exception to the TradingView-first rule, 2026-11-18). Census, registration, one run.

    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --plan
    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --census               # outcome-blind: admission + signal geometry
    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --register --dry-run   # on a temporary registry copy
    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --register --approved  # only after the owner approves that exact event
    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --check                # 0 = registered, not yet run
    OMP_NUM_THREADS=1 python3 scripts/research/sweep_ifvg_study.py --run                  # once

Rules: docs/research/sweep_ifvg/SPEC_v1.json. Code: src/research/sweep_ifvg.py, src/research/sweep_ifvg_stats.py.
Simulation only. Protected windows are refused by src/data_acquisition/protected.assert_permitted before any file is read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

SID = "MNQ_SWEEP_IFVG_V1"
OUT = ROOT / "reports/research/sweep_ifvg_v1"
TIMESTAMP = "2026-11-18"
PINNED = {"spec": "docs/research/sweep_ifvg/SPEC_v1.json", "rules_engine": "src/research/sweep_ifvg.py",
          "statistics": "src/research/sweep_ifvg_stats.py", "tests_rules": "tests/test_sweep_ifvg.py",
          "tests_statistics": "tests/test_sweep_ifvg_stats.py", "study_script": "scripts/research/sweep_ifvg_study.py"}
WINDOWS = {"discovery": {"raw": "data/futures/nq_hist_2010_2018_v1/raw", "calendar": "configs/calendars/nyse_rth_2010-06-07_2018-12-31_nq_hist_v1.json",
                         "start": date(2010, 6, 7), "end": date(2014, 12, 31)},
           "replication": {"raw": "data/futures/c1_hist_b_v1/raw", "calendar": "configs/calendars/nyse_rth_2019-05-06_2022-10-21_c1_hist_b_v1.json",
                           "start": date(2019, 5, 6), "end": date(2022, 10, 21)}}
REPLICATES = 200
EXITS = (1.0, 1.5, 2.0)


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def spec() -> dict:
    return {"id": "MNQ-SWEEP-IFVG-v1", "files_sha256": {k: sha(ROOT / v) for k, v in PINNED.items()},
            "windows": {k: {"start": str(v["start"]), "end": str(v["end"]), "raw": v["raw"]} for k, v in WINDOWS.items()},
            "control_replicates": REPLICATES, "exploratory_exits_r": list(EXITS), "trials": 8}


def spec_sha(s: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(s or spec(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def registration_kwargs(s: dict) -> dict:
    return dict(hypothesis="MNQ long after a sell-side liquidity sweep (prior RTH / Asia / London low) and reclaim, confirmed by a bullish "
                           "inversion of a bearish 5-minute FVG (Arm B), targeting untaken buy-side liquidity at 1R-2R, has positive after-cost "
                           "expectancy that exceeds matched random long entries with the same exits and exceeds sweep-and-reclaim alone (Arm A).",
                strategy_id=SID, spec_sha256=spec_sha(s),
                parameters={"kind": "formal_trading_rule", "engine": "replay_resting_limit_v2 + STRUCTURAL_EXIT_V1",
                            "owner_directive": "2026-11-18 one-study exception to the 2026-11-17 TradingView-first restriction; Databento NQ 1m; MNQ economics",
                            "spec": s, "trials": 8, "benchmarks": ["C_A", "C_B matched random long twins, 200 replicates each"],
                            "hypotheses": ["H1", "H2", "H3", "H4"], "multiplicity": "Holm over H1-H4, alpha 0.05 one-sided"},
                instrument="MNQ (NQ 1m prices)", timeframe="5m signals on 1m replay",
                partition="discovery NQ 2010-06-07..2014-12-31 (2010-06..2011-11-18 fresh; 2011-11-21..2014 partly exposed at 5m); "
                          "replication NQ 2019-05-06..2022-10-21 (consumed, consistency only)",
                status="REGISTERED_BEFORE_RUN", timestamp=TIMESTAMP, source="scripts/research/sweep_ifvg_study.py")


def registrations(rows=None):
    rows = registry.read_registry() if rows is None else rows
    return [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == SID]


def register(dry_run: bool, approved: bool) -> dict:
    s = spec()
    if dry_run:
        old = registry.PATH
        tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
        shutil.copy2(old, tmp)
        before = sha(old)
        registry.PATH = tmp
        try:
            registry.register_experiment(**registration_kwargs(s))
            rows = registry.read_registry()
        finally:
            registry.PATH = old
        ev = registrations(rows)[-1]
        return {"dry_run": True, "real_registry_unchanged": sha(old) == before, "rows_on_copy": len(rows), "event": ev}
    if not approved:
        raise SystemExit("refused: --approved is required (owner approval of the exact dry-run event)")
    if registrations():
        raise SystemExit(f"refused: {SID} already registered")
    registry.register_experiment(**registration_kwargs(s))
    return {"registered": registrations()[-1]}


def outcomes_recorded():
    return [r for r in registry.read_registry() if r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == SID]


def check() -> int:
    regs = registrations()
    if len(regs) != 1 or regs[0]["spec_sha256"] != spec_sha():
        print(f"NOT REGISTERED (or the pinned files changed): {len(regs)} registration(s); current spec {spec_sha()[:12]}")
        return 1
    if outcomes_recorded() or (OUT / "RESULTS.json").exists():
        print("ALREADY RUN: never run again")
        return 2
    print(f"REGISTERED {regs[0]['experiment_id'][:12]}, spec {spec_sha()[:12]}: ready for the one run")
    return 0


def prepare(name: str) -> dict:
    from src.research import sweep_ifvg as sx
    w = WINDOWS[name]
    t0 = time.time()
    prep = sx.prepare_window(ROOT / w["raw"], ROOT / w["calendar"], w["start"], w["end"])
    print(f"{name}: {len(prep['admitted'])}/{len(prep['scheduled'])} sessions admitted, {len(prep['info']['roll_sessions'])} rolls "
          f"({time.time() - t0:.0f}s)", flush=True)
    return prep


def admission_summary(prep: dict) -> dict:
    lv = prep["levels"]
    n = len(prep["admitted"])
    have = {k: sum(k in lv[d]["sell"] for d in prep["admitted"]) for k in ("PDL", "ASIA_LOW", "LONDON_LOW")}
    have.update({k: sum(k in lv[d]["buy"] for d in prep["admitted"]) for k in ("PDH", "ASIA_HIGH", "LONDON_HIGH")})
    refused = prep["admission"]["refused"]
    return {"scheduled": len(prep["scheduled"]), "admitted": n, "admitted_share": n / len(prep["scheduled"]),
            "refused": len(refused), "refused_examples": [{"session": r["session"], "issues": r["issues"][:2]} for r in refused[:8]],
            "evaluation_sessions": len(prep["info"]["evaluation_sessions"]), "roll_sessions": len(prep["info"]["roll_sessions"]),
            "levels_available_at_open": have}


def census() -> dict:
    """Outcome-blind: admission, level availability, setup counts and signal geometry. No orders, fills or exits."""
    from src.research import sweep_ifvg as sx
    from src.research import sweep_ifvg_stats as S
    out = {"spec_sha256": spec_sha(), "kind": "OUTCOME_BLIND_CENSUS", "computed_at": datetime.now(timezone.utc).isoformat(), "windows": {}}
    for name in WINDOWS:
        prep = prepare(name)
        ev = prep["info"]["evaluation_sessions"]
        res = {"admission": admission_summary(prep), "arms": {}}
        for arm in ("A", "B"):
            log = sx.census(prep["data"], prep["info"], prep["levels"], prep["regimes"], arm)
            roll = set(prep["info"]["roll_sessions"])
            sig_nonroll = sum(1 for r in log if r["status"] == "SIGNAL" and r["session"] not in roll)
            geo = S.stop_and_size_census(log)
            res["arms"][arm] = {"frequency": S.setup_frequency(log, ev), "signals_outside_roll_sessions": sig_nonroll, "geometry": geo}
            if name == "discovery":
                fresh = [r for r in log if r["session"] <= S.FRESH_END]
                res["arms"][arm]["fresh_slice_signals"] = sum(r["status"] == "SIGNAL" for r in fresh)
                years = len(ev) / 252
                upper = sig_nonroll
                res["arms"][arm]["power_upper_bound"] = {f"{e:+.2f}R": round(S.power_one_sided(upper, e), 3) for e in (.10, .15, .25, .35)}
                res["arms"][arm]["signals_per_year"] = upper / years if years else None
        out["windows"][name] = res
        del prep
    OUT.mkdir(parents=True, exist_ok=True)
    body = json.dumps(out, indent=1, default=str)
    (OUT / "CENSUS.json").write_text(body)
    (OUT / "CENSUS.sha256").write_text(hashlib.sha256(body.encode()).hexdigest())
    return out


def run() -> dict:
    """The one registered run. Refuses unless registered with the current pinned files and never run before."""
    import numpy as np
    import pandas as pd
    from src.backtest import replay_engine as base
    from src.paper_execution.runner import minute_frame
    from src.research import risk_scenarios as rs
    from src.research import sweep_ifvg as sx
    from src.research import sweep_ifvg_stats as S
    if check() != 0:
        raise SystemExit("refused: not registered with the current pinned files, or already run")
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"spec_sha256": spec_sha(), "study_id": "MNQ-SWEEP-IFVG-v1", "started_at": datetime.now(timezone.utc).isoformat(), "windows": {}}
    invalid, ledgers = [], {}
    for name in WINDOWS:
        prep = prepare(name)
        adm = admission_summary(prep)
        if name == "discovery" and adm["admitted_share"] < .80:
            invalid.append(f"discovery admission {adm['admitted_share']:.1%} < 80%")
        data, info, lv, rg = prep["data"], prep["info"], prep["levels"], prep["regimes"]
        win = {"admission": adm, "arms": {}, "exploratory": {}, "controls": {}}
        engines = {}
        for arm in ("A", "B"):
            for slip in (1, 3):
                t0 = time.time()
                e = sx.run_arm(data, info, lv, rg, arm, slip=slip)
                problems = sx.audit_trades(e)
                if problems:
                    invalid.append(f"{name} {arm} slip{slip}: {problems[:3]}")
                engines[(arm, slip)] = e
                df = S.rows(e.trades)
                key = f"{arm}_slip{slip}"
                win["arms"][key] = {"summary": S.summary(df), "dispositions": dict(pd.Series([d["disposition"] for d in e.decisions]).value_counts()),
                                    "frequency": S.setup_frequency(e.strategy.log, info["evaluation_sessions"]), "audit_problems": problems,
                                    "mll_fit": S.mll_fit(e.sessions), "chain": e.chain}
                if slip == 1:
                    win["arms"][key]["fee_x2"] = S.fee_sensitivity(df)
                    if name == "discovery":
                        win["arms"][key]["fresh_slice"] = S.summary(df[df.session <= S.FRESH_END])
                    sized = {}
                    for budget in (1000, 500, 250):
                        tr = [{"session": t["session"], "entry_ms": t["entry_time"], "dir": 1, "entry_px": t["entry"], "stop_px": t["initial_stop"],
                               "exit_px": t["exit"], "prior5": None} for t in e.trades]
                        prod = rs.load_policy()["products"]["MNQ"]
                        sized[budget] = rs.summarize(rs.resize(tr, prod, budget), budget, len(info["evaluation_sessions"]) / 252, "MNQ")
                    win["arms"][key]["risk_scenarios"] = sized
                ledgers[f"{name}_{key}"] = e.trades
                print(f"{name} {key}: {len(e.trades)} trades, mean R {df.net_r.mean() if len(df) else float('nan'):+.4f} ({time.time() - t0:.0f}s)", flush=True)
            for rr in EXITS:
                for slip in (1, 3):
                    e = sx.run_arm(data, info, lv, rg, arm, target="FIXED_R", reward=rr, slip=slip)
                    if sx.audit_trades(e):
                        invalid.append(f"{name} {arm} R{rr} slip{slip}: audit")
                    win["exploratory"][f"{arm}_R{rr:g}_slip{slip}"] = {"label": "EXPLORATORY_SENSITIVITY", "summary": S.summary(S.rows(e.trades))}
        # matched random controls (base cost), one twin per executed base-cost trade, 200 replicates
        frame = prep["frame"]
        sessions = info["evaluation_sessions"]
        for arm in ("A", "B"):
            real = [d for d in engines[(arm, 1)].decisions if d["disposition"] == "FILLED"]
            means, fills, twins = [], [], []
            for k in range(REPLICATES):
                sched, rows_ = sx.twin_schedule(real, rg, [s for s in sessions if s not in set(info["roll_sessions"])], seed=20261118 + k)
                twins.append(len(sched))
                if not sched:
                    continue
                days = sorted({d for d, _ in sched})
                sub = minute_frame(frame[frame.session_end_date.isin(days)].reset_index(drop=True), "MNQ")
                ce = sx.run_twins(sub, {"evaluation_sessions": days, "roll_sessions": []}, sched, slip=1, tag=f"{arm}{k}")
                if sx.audit_trades(ce):
                    invalid.append(f"{name} control {arm} rep {k}: audit")
                fills.append(len(ce.trades))
                means.append(float(np.mean([t["net_r"] for t in ce.trades])) if ce.trades else math.nan)
            win["controls"][f"C_{arm}"] = {"replicates": REPLICATES, "twins_scheduled_mean": float(np.mean(twins)), "fills_mean": float(np.mean(fills)) if fills else 0,
                                           "replicate_mean_r": {"mean": float(np.nanmean(means)) if means else None,
                                                                "q05": float(np.nanquantile(means, .05)) if means else None,
                                                                "q95": float(np.nanquantile(means, .95)) if means else None},
                                           "means": means}
            print(f"{name} control C_{arm}: mean of means {np.nanmean(means) if means else float('nan'):+.4f}", flush=True)
        result["windows"][name] = win
        del prep, engines, frame
    d = result["windows"]["discovery"]
    b = S.rows(ledgers["discovery_B_slip1"])
    a = S.rows(ledgers["discovery_A_slip1"])
    t = S.tests(b, a, d["controls"]["C_B"]["means"], d["controls"]["C_A"]["means"])
    years = d["admission"]["evaluation_sessions"] / 252
    result["tests"] = t
    result["qualification_B_reported_not_gating"] = S.qualification(b, S.rows(ledgers["discovery_B_slip3"]), years)
    result["verdict"] = S.verdict(invalid=invalid, b_trades=len(b), t=t, b_stress=d["arms"]["B_slip3"]["summary"],
                                  b_replication=result["windows"]["replication"]["arms"]["B_slip1"]["summary"])
    result["invalid_reasons"] = invalid
    result["completed_at"] = datetime.now(timezone.utc).isoformat()
    result["limitations"] = ["NQ prices with MNQ economics; MNQ did not trade before 2019", "1-minute bars: intrabar order unknown, stop assumed first",
                             "queue position and partial fills not modelled", "discovery 2011-11..2014 partly exposed at 5m; replication window consumed",
                             "Asia/London levels from Databento overnight bars (thin in 2010-14)", "development evidence only; not validation"]
    body = json.dumps(result, indent=1, default=str)
    (OUT / "RESULTS.json").write_text(body)
    h = hashlib.sha256(body.encode()).hexdigest()
    (OUT / "RESULTS.sha256").write_text(h)
    (OUT / "LEDGERS.json").write_text(json.dumps(ledgers, default=str))
    registry.record_spec_experiment_outcome(strategy_id=SID, spec_sha256=spec_sha(),
                                            outcome={"results_sha256": h, "study_verdict": result["verdict"]["verdict"],
                                                     "p_holm": {k: v["holm_p"] for k, v in t.items()}},
                                            status=result["verdict"]["verdict"], source="scripts/research/sweep_ifvg_study.py",
                                            recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--census", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--approved", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--run", action="store_true")
    a = ap.parse_args()
    if a.plan:
        print(json.dumps({"spec_sha256": spec_sha(), **spec()}, indent=1))
    elif a.census:
        out = census()
        print(json.dumps({k: {"admission": v["admission"], "arms": {arm: {kk: vv for kk, vv in x.items() if kk != "frequency"} | {"signals": x["frequency"]["signals"], "status": x["frequency"]["candidates_by_status"]}
                                                                         for arm, x in v["arms"].items()}} for k, v in out["windows"].items()}, indent=1, default=str))
    elif a.register:
        print(json.dumps(register(a.dry_run, a.approved), indent=1, default=str))
    elif a.check:
        return check()
    elif a.run:
        r = run()
        print(json.dumps({"verdict": r["verdict"], "tests": r["tests"]}, indent=1, default=str))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
