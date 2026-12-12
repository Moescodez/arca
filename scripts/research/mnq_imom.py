#!/usr/bin/env python3
"""TF-MNQ-IMOM-v1 runner (owner approval 2026-11-12). Each step refuses unless the previous one is on record.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_imom.py v2 register   # approval + 7 registrations, spec sha256
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_imom.py v2 bind       # implementation, runtime and data hashes
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_imom.py v2 stage-d    # development gate (MNQ, MES)
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_imom.py v2 stage-e    # only after a recorded GO
v1 is closed (TF-MNQ-IMOM-v1-TECHNICAL-FAILURE-1); its runs are kept as they were.
Every step runs once. Outputs go to reports/research/mnq_imom_v1/ and never overwrite.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "scripts", ROOT / "scripts/research"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import pandas as pd  # noqa: E402

import c1_hist_b as Bscript  # noqa: E402  (Candidate B's runner: RAW, SYMBOLS, calendar(), ADMISSION_V2)
from src.backtest.gold import registry_events as events  # noqa: E402
from src.paper_execution import environment  # noqa: E402
from src.paper_execution import topstep_rules as tr  # noqa: E402
from src.paper_execution.runner import minute_frame  # noqa: E402
from src.research import c1_hist_b as B  # noqa: E402
from src.research import mnq_imom as M  # noqa: E402
from src.research.experiment_registry import read_registry, record_spec_experiment_outcome, register_experiment  # noqa: E402

VERSION = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in M.SPECS else "v1"
SPEC_PATH = M.SPECS[VERSION]
OUT = ROOT / f"reports/research/mnq_imom_{VERSION}"
SOURCE = "scripts/research/mnq_imom.py"
_ID = f"TF-MNQ-IMOM-{VERSION}"
APPROVAL, BINDING, GATE, RESULT_EVENT = (f"{_ID}-APPROVAL-1", f"{_ID}-BINDING-1", f"{_ID}-STAGE-D-GATE-1", f"{_ID}-STAGE-E-RUN-1")
IMPLEMENTATION = ("src/research/mnq_imom.py", "scripts/research/mnq_imom.py", "tests/test_mnq_imom.py",
                  "src/paper_execution/runner.py", "src/paper_execution/c1_policy.py", "src/paper_execution/report.py",
                  "src/paper_execution/forward_stats.py", "src/paper_execution/topstep_rules.py", "src/paper_execution/profiles.py",
                  "src/backtest/replay_engine.py", "src/research/c1_hist_b.py", "scripts/research/c1_hist_b.py",
                  "src/research/prospective_futures_collector.py")


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def registrations(spec: dict) -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in spec["trials"]]


def register() -> int:
    spec, spec_sha = M.load_spec(SPEC_PATH)
    if registrations(spec):
        raise SystemExit(f"refused: {spec['id']} trials are already registered")
    proposal = ROOT / spec["approval"]["proposal"]
    if sha(proposal) != spec["approval"]["proposal_sha256"]:
        raise SystemExit("refused: the proposal changed after approval")
    if spec.get("supersedes") and not events.find("research_decision", f"{spec['supersedes']['id']}-TECHNICAL-FAILURE-1"):
        raise SystemExit("refused: the superseded version's failure record is missing")
    events.record("research_decision", APPROVAL, {
        "approved": spec["approval"]["owner"], "supersedes": spec.get("supersedes"), "changes": spec["approval"].get("changes_from_v1"), "proposal": spec["approval"]["proposal"], "proposal_sha256": spec["approval"]["proposal_sha256"],
        "spec": "docs/research/mnq_imom/SPEC_v1.json", "spec_sha256": spec_sha, "trials": sorted(spec["trials"]),
        "clarification_before_registration": spec["approval"]["clarification_before_registration"],
        "no_price_data_opened_before": True}, source=SOURCE)
    stamp = now()
    for trial, t in sorted(spec["trials"].items()):
        run = spec["runs"][t["run"]]
        ok = register_experiment(
            hypothesis=spec["hypothesis"], strategy_id=trial, spec_sha256=spec_sha,
            parameters={"run": t["run"], "role": t["role"], "stage": run["stage"], "market": run["market"], "strategy": run["strategy"],
                        "layer": run["layer"], "slip_ticks": run["slip"], "reward": t["reward"]},
            instrument=run["market"] if run["stage"] == "D" else "MNQ (NQ bars)", timeframe="1m",
            partition="development_2025-03-17_2026-01-02" if run["stage"] == "D" else "historical_test_reused_window_2019-05-06_2022-10-21",
            status="REGISTERED", timestamp=stamp, source=SOURCE)
        print(("registered " if ok else "already present ") + trial)
    return 0


def bound() -> tuple[dict, str, dict]:
    spec, spec_sha = M.load_spec(SPEC_PATH)
    regs = registrations(spec)
    if len(regs) != len(spec["trials"]) or any(r["spec_sha256"] != spec_sha for r in regs):
        raise SystemExit("refused: the 7 registrations bound to this spec are not all present")
    rec = events.find("research_decision", BINDING)
    if not rec:
        raise SystemExit("refused: run `bind` first")
    binding = rec[-1]["payload"]
    changed = [p for p, h in binding["implementation"].items() if sha(ROOT / p) != h]
    drift = [k for k, v in binding["runtime"].items() if environment.runtime().get(k) != v]
    if changed or drift:
        raise SystemExit(f"refused: implementation or runtime changed since binding: {changed + drift}")
    return spec, spec_sha, binding


def bind() -> int:
    spec, spec_sha = M.load_spec(SPEC_PATH)
    if len(registrations(spec)) != len(spec["trials"]):
        raise SystemExit("refused: register first")
    if events.find("research_decision", BINDING):
        raise SystemExit("refused: the binding is written once")
    import diagnose_htf_study as diagnose
    dev = {}
    for market, m in spec["data"]["stage_D"]["markets"].items():
        info = diagnose.load_market_binding(market)
        if info["sha256"] != m["sha256"] or sha(ROOT / info["snapshot"]) != m["sha256"]:
            raise SystemExit(f"refused: {market} development snapshot differs from the spec")
        dev[market] = {"snapshot": info["snapshot"], "sha256": m["sha256"], "evaluation_sessions": len(info["evaluation_sessions"]),
                       "first": info["evaluation_sessions"][0], "last": info["evaluation_sessions"][-1]}
    e = spec["data"]["stage_E"]
    if sha(ROOT / e["binding"]) != e["binding_sha256"]:
        raise SystemExit("refused: Candidate B's ADMISSION_v2 differs from the spec")
    events.record("research_decision", BINDING, {
        "spec_sha256": spec_sha, "implementation": {p: sha(ROOT / p) for p in IMPLEMENTATION}, "runtime": environment.runtime(),
        "stage_D": dev, "stage_E": {"binding": e["binding"], "binding_sha256": e["binding_sha256"],
                                    "canonical_bars_sha256": e["canonical_bars_sha256"], "reuse_disclosure": e["class"]},
        "label": "Binding written before any outcome. Nothing here is a strategy result."}, source=SOURCE)
    print("bound")
    return 0


def _dev_market(market: str, spec: dict):
    import diagnose_htf_study as diagnose
    info = diagnose.load_market_binding(market)
    if sha(ROOT / info["snapshot"]) != spec["data"]["stage_D"]["markets"][market]["sha256"]:
        raise SystemExit(f"refused: {market} snapshot hash differs")
    frame = pd.read_pickle(ROOT / info["snapshot"])
    keep = set(info["admitted_sessions"])
    frame = frame[frame["session_end_date"].astype(str).isin(keep)].copy()
    return minute_frame(frame, market), info


def stage_d() -> int:
    spec, spec_sha, binding = bound()
    if events.find("research_decision", GATE):
        raise SystemExit("refused: Stage D has already run (one run only)")
    out = OUT / "stage_d"
    out.mkdir(parents=True, exist_ok=False)
    results, all_reports = {}, {}
    for market in ("MNQ", "MES"):
        data, info = _dev_market(market, spec)
        cal = tr.Calendar(info["calendar_source"])
        reports = M.run_stage(out / market, stage="D", market=market, data=data, spec=spec, spec_sha=spec_sha, calendar=cal,
                              scheduled=info["scheduled_sessions"], evaluation=info["evaluation_sessions"],
                              feed={"kind": "development_replay", "product": market, "snapshot_sha256": info["sha256"],
                                    "spec_sha256": spec_sha, "binding": BINDING})
        all_reports[market] = (reports, info["evaluation_sessions"])
        results[market] = M.descriptive(spec, reports, info["evaluation_sessions"], "D")
    mnq_reports, mnq_eval = all_reports["MNQ"]
    gate = M.stage_d_gate(spec, mnq_reports, mnq_eval, M.signals_of(spec, mnq_reports, spec["stage_D_gate"]["trial"]))
    body = {"id": spec["id"], "stage": "D", "spec_sha256": spec_sha, "class": spec["data"]["stage_D"]["class"],
            "gate": gate, "descriptive": results, "written_at": now()}
    (out / "STAGE_D.json").write_text(json.dumps(body, indent=1, default=str) + "\n")
    for market, res in results.items():
        for trial, d in res.items():
            record_spec_experiment_outcome(strategy_id=trial, spec_sha256=spec_sha, status="EXECUTED_DEVELOPMENT_DESCRIPTIVE",
                                           source=SOURCE, recorded_at=now(),
                                           outcome={**d, "stage_d_sha256": sha(out / "STAGE_D.json"), "gate": gate["decision"]})
    events.record("research_decision", GATE, {"decision": gate["decision"], "rule": gate["rule"], "mean_gross_usd": gate["mean_gross_usd"],
                                              "fill_rate": gate["fill_rate"], "signals": gate["signals"], "trades": gate["trades"],
                                              "stage_d_sha256": sha(out / "STAGE_D.json"),
                                              "consequence": "Stage E may run" if gate["decision"] == "GO" else "Stage E's window stays unused; final for this id"},
                  source=SOURCE)
    print(json.dumps({"gate": gate, "MES": results["MES"]}, indent=1, default=str))
    return 0


def stage_e() -> int:
    spec, spec_sha, binding = bound()
    gate = events.find("research_decision", GATE)
    if not gate or gate[-1]["payload"]["decision"] != "GO":
        raise SystemExit("refused: Stage E needs a recorded Stage D GO")
    if events.find("research_decision", RESULT_EVENT):
        raise SystemExit("refused: Stage E has already run (one run only)")
    bspec, _ = B.load_spec()
    cal = Bscript.calendar(bspec)
    admission = json.loads((ROOT / spec["data"]["stage_E"]["binding"]).read_text())
    raw = B.load_raw(Bscript.RAW, Bscript.SYMBOLS)
    adm = B.admit(raw, cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    if frame_sha != spec["data"]["stage_E"]["canonical_bars_sha256"] or adm["admitted"][bspec["warmup_sessions"]:] != admission["evaluation_sessions"]:
        raise SystemExit("refused: re-admitted bars differ from Candidate B's binding")
    evaluation = admission["evaluation_sessions"]
    calendar = tr.Calendar(cal["source"], early_close={datetime.fromisoformat(d).date(): datetime.strptime(t, "%H:%M").time()
                                                       for d, t in cal["early_close"].items()})
    out = OUT / "stage_e"
    out.mkdir(parents=True, exist_ok=False)
    reports = M.run_stage(out, stage="E", market="MNQ", data=minute_frame(frame, "NQ"), spec=spec, spec_sha=spec_sha,
                          calendar=calendar, scheduled=cal["scheduled_sessions"], evaluation=evaluation,
                          feed={"kind": "preregistered_historical_test_reused_window", "product": "NQ", "source": "Databento GLBX.MDP3",
                                "spec_sha256": spec_sha, "canonical_bars_sha256": frame_sha, "binding": BINDING})
    result = M.evaluate(spec, reports, evaluation)
    desc = M.descriptive(spec, reports, evaluation, "E")
    signals = {trial: M.signals_of(spec, reports, trial) for trial in spec["trials"] if spec["runs"][spec["trials"][trial]["run"]]["stage"] == "E"}
    body = {"id": spec["id"], "stage": "E", "spec_sha256": spec_sha, "canonical_bars_sha256": frame_sha, "evaluation_sessions": len(evaluation),
            "verdict": result["verdict"], "label": result["label"], "primary_trades": result["primary_trades"],
            "H1": result["H1_mean_net_r"], "H2": result["H2_vs_control"], "H3": result["H3_stress"], "holm_adjusted_p": result["holm_adjusted_p"],
            "signals": signals, "descriptive": desc, "status": "UNVERIFIED until the independent rebuild matches", "written_at": now()}
    (out / "RESULT.json").write_text(json.dumps(body, indent=1, default=str) + "\n")
    events.record("research_decision", RESULT_EVENT, {"result_sha256": sha(out / "RESULT.json"), "verdict": result["verdict"],
                                                      "label": result["label"], "primary_trades": result["primary_trades"],
                                                      "status": "UNVERIFIED: independent rebuild pending"}, source=SOURCE)
    print(json.dumps({k: body[k] for k in ("verdict", "label", "primary_trades", "H1", "H2", "H3", "signals")}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a not in M.SPECS]
    step = args[0] if args else ""
    steps = {"register": register, "bind": bind, "stage-d": stage_d, "stage-e": stage_e}
    if step not in steps:
        raise SystemExit("usage: register|bind|stage-d|stage-e")
    raise SystemExit(steps[step]())
