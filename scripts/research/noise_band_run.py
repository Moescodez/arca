"""NOISEBAND-NQ-v1: the single registered run.

Owner approvals:
- 2026-11-25: "approve admission and registration";
- the run itself needs a separate "run" approval.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/noise_band_run.py --approved

The script refuses to run when:
- the spec hash differs from SPEC_v1.sha256;
- any pinned code or input hash has changed;
- the five registrations for this spec are not in the registry;
- RESULT.json already exists (one run only; never rerun).

It writes reports/research/noise_band_v1/RESULT.json, which holds every trade (the saved fills for risk scenarios),
the summaries, the benchmarks, Holm, the condition map, the DSR and the verdict from SPEC §decisions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC = ROOT / "docs/research/noise_band/SPEC_v1.json"
SPEC_SHA_FILE = ROOT / "docs/research/noise_band/SPEC_v1.sha256"
OUT = ROOT / "reports/research/noise_band_v1/RESULT.json"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def preflight() -> dict:
    spec_sha = sha(SPEC)
    if spec_sha != SPEC_SHA_FILE.read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    spec = json.loads(SPEC.read_text())
    for path, want in spec["code_sha256"].items():
        if sha(ROOT / path) != want:
            raise SystemExit(f"code changed since freeze: {path}")
    from src.research.experiment_registry import read_registry
    regs = {r["strategy_id"] for r in read_registry()
            if r["event_type"] == "experiment_registration" and r.get("spec_sha256") == spec_sha}
    missing = sorted(set(t["registry_strategy_id"] for t in spec["trials"]) - regs)
    if missing:
        raise SystemExit(f"not registered: {missing}")
    if OUT.exists():
        raise SystemExit("RESULT.json exists: the study runs once")
    return {"spec": spec, "spec_sha256": spec_sha}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--approved", action="store_true", help="owner approved this run")
    args = ap.parse_args(argv)
    if not args.approved:
        raise SystemExit("needs --approved (owner approval of the run)")
    pf = preflight()
    spec = pf["spec"]

    from src.research import deflated_sharpe as DS
    from src.research import noise_band as NB
    from src.research import noise_band_data as D
    from src.research.experiment_registry import registry_multiple_testing

    pinned = spec["inputs_sha256"]
    draws, seed = spec["benchmark"]["draws"], spec["benchmark"]["seed"]
    out = {"study": NB.STUDY_ID, "spec_sha256": pf["spec_sha256"],
           "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "arms": {}, "provenance": {}}
    data = {}
    for arm in ("T1", "T3", "T4"):
        data[arm], prov = D.load(arm, pinned)
        out["provenance"].update(prov)
        out["provenance"][f"{arm}_structure"] = D.structure(data[arm])

    runs = {"T1": ("T1", "T1"), "T2": ("T1", "T2"), "T3": ("T3", "T1"), "T4": ("T4", "T1")}
    pvals = {}
    for trial, (arm, variant) in runs.items():
        base = NB.run_window(data[arm], variant, slip_ticks=1)
        stress = NB.run_window(data[arm], variant, slip_ticks=3)
        bench = NB.random_direction_benchmark(base["trades"], draws=draws, seed=seed)
        rec = {"base_1_tick": NB.summarize(base), "stress_3_tick": NB.summarize(stress), "random_direction": bench,
               "trades": base["trades"], "unfilled": base["unfilled"]}
        net = [t["net_R"] for t in base["trades"]]
        if len(net) >= 3:
            rec["dsr"] = DS.report_at_counts(net, {"family": spec["dsr"]["family_trials"],
                                                   "programme_upper_bound": int(registry_multiple_testing()["registered_trials"])})
        out["arms"][trial] = rec
        if trial in spec["holm_family"] and bench.get("p_value") is not None:
            pvals[trial] = bench["p_value"]
        del base, stress
    out["holm"] = NB.holm(pvals) if pvals else {}

    c1_trades = out["arms"]["T3"]["trades"] + out["arms"]["T4"]["trades"]
    feats = {**NB.session_features(data["T3"]), **NB.session_features(data["T4"])}
    out["condition_map_C1"] = NB.condition_map(c1_trades, feats)

    t1 = out["arms"]["T1"]
    s1 = t1["base_1_tick"]
    n1 = s1.get("trades", 0)
    entries = n1 + len(t1["unfilled"])
    rules = spec["decisions"]
    if entries and len(t1["unfilled"]) / entries > rules["invalid_if_unfilled_share_above"]:
        verdict = "INVALID_TEST"
    elif n1 < rules["min_t1_trades"]:
        verdict = "INSUFFICIENT_SAMPLE"
    elif (s1["mean_net_R"] > 0 and out["holm"].get("T1", 1.0) < rules["alpha"]
          and t1["random_direction"]["percentile"] >= rules["min_random_percentile"]):
        verdict = "DISCOVERY_SUPPORTED"
    elif any(out["arms"][a]["base_1_tick"].get("mean_net_R", 0) > 0 and out["holm"].get(a, 1.0) < rules["alpha"]
             for a in ("T3", "T4")):
        verdict = "DECAYED_AFTER_PUBLICATION"
    else:
        verdict = "NO_SUPPORTED_EDGE"
    out["verdict"] = verdict
    out["verdict_note"] = ("Development evidence only. DISCOVERY_SUPPORTED earns a qualification check (gates v2) and, if "
                           "passed, a forward-paper proposal; nothing here is a trading candidate.")
    out["finished_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, default=float))
    print(json.dumps({"verdict": verdict, "holm": out["holm"],
                      **{k: {x: v["base_1_tick"].get(x) for x in ("trades", "mean_net_R", "t_net", "bootstrap_ci95_mean_net_R")}
                         for k, v in out["arms"].items()}}, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
