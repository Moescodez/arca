#!/usr/bin/env python3
"""F1 gold forecasting experiment (spec: src/backtest/gold/f1_spec.py).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_f1.py --fit    # development only; freezes and registers coefficients and both trials
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/run_f1.py --run    # once, on the admitted validation window, with the frozen coefficients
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

from src.backtest.gold import f1_eval, f1_features as ff, f1_spec, registry_events as events, session_engine as se, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_f1_v1"
VAL = CR / "gold_mgc_validation_v1"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, indent=2, default=float) + "\n")


def eligible(table: pd.DataFrame, partition: str) -> set:
    t = table[table.partition == partition]
    bad = t.roll_event | (t.early_close == True) | (t.calendar_reason == "window_not_fully_open")  # noqa: E712
    return set(t[~bad].session)


def dev_market():
    adm = json.loads((CR / "gold_mgc_v1/admission_v3.json").read_text())
    if sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Development snapshot changed")
    frame, table = pd.read_csv(ROOT / adm["snapshot"]), pd.read_csv(CR / "gold_mgc_v1/admission_sessions_v3.csv")
    return frame, table, adm["snapshot_sha256"]


def code_hashes():
    return {str(Path(p).relative_to(ROOT)): sha(p) for p in (__file__, ff.__file__, f1_eval.__file__, f1_spec.__file__, se.__file__)}


def fit():
    if OUT.exists():
        raise SystemExit("⚠️ F1 already fitted. Nothing repeated.")
    if any(r.get("strategy_id") in (f1_spec.TRIAL_MAGNITUDE, f1_spec.TRIAL_DIRECTION) for r in registry.read_registry()):
        raise SystemExit("⚠️ F1 trials already registered.")
    if (ROOT / "data/futures/gold_mgc_v1/validation").exists():
        raise SystemExit("⚠️ Validation bars exist already; coefficients must be frozen before any 2026 bar is on disk")
    frame, table, snap = dev_market()
    m = se.Market(frame, table)
    dev_sessions = [s for s in m.order if specs.partition_of(s) == "development"]
    rows, skipped = ff.dataset(m, dev_sessions, eligible(table, "development"), set(f1_spec.ANNOUNCEMENT_DAYS))
    coef = f1_eval.fit(rows)
    insample = f1_eval.evaluate(rows, f1_eval.predict(coef, rows))
    write(OUT / "coefficients.json", coef)
    write(OUT / "development_rows.json", {"rows": rows, "skipped": skipped})
    write(OUT / "development_insample.json", {"note": "In-sample, for reference only; not evidence", **insample})
    frozen = {"spec_sha256": f1_spec.spec_sha256(), "coefficients_sha256": sha(OUT / "coefficients.json"), "development_snapshot_sha256": snap,
              "development_rows": len(rows), "development_skipped": len(skipped), "code_sha256": code_hashes(), "frozen_at": datetime.now(timezone.utc).isoformat()}
    write(OUT / "freeze.json", frozen)
    (OUT / "freeze.sha256").write_text(sha(OUT / "freeze.json") + "\n")
    events.record("research_decision", f1_spec.NAME, {"instrument": "MGC", "spec": f1_spec.SPEC, "frozen": frozen, "approved": "owner, 2026-11-04"},
                  source="src/backtest/gold/f1_spec.py")
    now = datetime.now(timezone.utc).isoformat()
    for trial, endpoint in ((f1_spec.TRIAL_MAGNITUDE, "primary: magnitude"), (f1_spec.TRIAL_DIRECTION, "secondary: direction")):
        registry.register_experiment(hypothesis=f"F1 {endpoint}: a frozen point-in-time model forecasts the MGC 08:20-13:30 ET {endpoint.split(': ')[1]} better than 3 causal baselines on validation 2026-H1",
                                     strategy_id=trial, spec_sha256=f1_spec.spec_sha256(), parameters={"plan_sha256": events.digest(frozen), "endpoint": endpoint,
                                     "coefficients_sha256": frozen["coefficients_sha256"]}, instrument="MGC", timeframe="08:20 ET decision, 08:20-13:30 horizon",
                                     partition="gold_mgc_validation_2026h1", status="REGISTERED_PREREGISTERED_FORECAST", timestamp=now, source=str(OUT.relative_to(ROOT)))
    print(json.dumps({"development_rows": len(rows), "skipped": len(skipped), "coefficients_sha256": frozen["coefficients_sha256"][:16],
                      "insample_r2_vs_M1": insample["magnitude"]["r2_oos_vs_M1"], "insample_brier_skill": insample["direction"]["brier_skill_vs_B2"]}, indent=1))


def run():
    frozen = json.loads((OUT / "freeze.json").read_text())
    if sha(OUT / "freeze.json") != (OUT / "freeze.sha256").read_text().strip() or sha(OUT / "coefficients.json") != frozen["coefficients_sha256"]:
        raise SystemExit("⚠️ Frozen coefficients changed")
    if frozen["spec_sha256"] != f1_spec.spec_sha256() or frozen["code_sha256"] != code_hashes():
        raise SystemExit("⚠️ Spec or code differs from the frozen F1")
    if (OUT / "validation_results.json").exists():
        raise SystemExit("⚠️ Validation already evaluated. Not repeated.")
    vadm = json.loads((VAL / "admission.json").read_text())
    events.require("dataset_admission", vadm["name"])
    if sha(ROOT / vadm["snapshot"]) != vadm["snapshot_sha256"]:
        raise SystemExit("⚠️ Validation snapshot changed")
    dframe, dtable, _ = dev_market()
    vframe, vtable = pd.read_csv(ROOT / vadm["snapshot"]), pd.read_csv(VAL / "admission_sessions.csv")
    if (vtable.session.map(specs.partition_of) != "validation").any():
        raise specs.SealedPartitionError("validation table holds a non-validation session")
    m = se.Market(pd.concat([dframe, vframe], ignore_index=True), pd.concat([dtable, vtable], ignore_index=True))
    val_sessions = [s for s in m.order if specs.partition_of(s) == "validation"]
    rows, skipped = ff.dataset(m, val_sessions, eligible(vtable, "validation"), set(f1_spec.ANNOUNCEMENT_DAYS))
    coef = json.loads((OUT / "coefficients.json").read_text())
    pred = f1_eval.predict(coef, rows)
    if len(rows) < 80:
        result = {"verdict": "INCONCLUSIVE_SAMPLE", "n": len(rows)}
        mag_v = dir_v = "INCONCLUSIVE_SAMPLE"
    else:
        result = f1_eval.evaluate(rows, pred)
        mag_v, dir_v = result["magnitude"]["verdict"], result["direction"]["verdict"]
    trials = sum(r["event_type"] == "experiment_registration" for r in registry.read_registry())
    out = {"n_validation": len(rows), "skipped": skipped, "first": rows[0]["session"] if rows else None, "last": rows[-1]["session"] if rows else None,
           **result, "registry_trials_at_run": trials, "labels": ["FORECAST ONLY, NO TRADING CLAIM", "MGC NOT XAUUSD"]}
    write(OUT / "validation_predictions.json", {"rows": rows, "predictions": {k: v.tolist() for k, v in pred.items()}})
    write(OUT / "validation_results.json", out)
    for trial, verdict in ((f1_spec.TRIAL_MAGNITUDE, mag_v), (f1_spec.TRIAL_DIRECTION, dir_v)):
        registry.record_experiment_outcome(strategy_id=trial, plan_sha256=events.digest(frozen), status="PREREGISTERED_VALIDATION_RESULT",
                                           outcome={"verdict": verdict, "n": len(rows), "results_sha256": sha(OUT / "validation_results.json")},
                                           source=str(OUT.relative_to(ROOT)), recorded_at=datetime.now(timezone.utc).isoformat())
    print(json.dumps({k: out[k] for k in ("n_validation", "first", "last")} | {"magnitude": mag_v, "direction": dir_v}, indent=1))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--fit", action="store_true"); g.add_argument("--run", action="store_true")
    fit() if a.parse_args().fit else run()
