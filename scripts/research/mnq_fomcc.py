#!/usr/bin/env python3
"""TF-MNQ-FOMCC-v1 runner. Each step refuses unless the previous one is on record; the run happens once.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc.py register   # needs spec.approval filled in first
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc.py bind       # implementation, runtime and data hashes
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc.py run        # NQ 2019-06..2022-10, development / reused
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc.py verify     # independent pandas rebuild
Outputs go to reports/research/mnq_fomcc_v1/ and never overwrite.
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

import c1_hist_b as Bscript  # noqa: E402  (Candidate B's runner: RAW, SYMBOLS, calendar())
from src.backtest.gold import registry_events as events  # noqa: E402
from src.paper_execution import environment  # noqa: E402
from src.paper_execution import topstep_rules as tr  # noqa: E402
from src.paper_execution.runner import minute_frame  # noqa: E402
from src.research import c1_hist_b as B  # noqa: E402
from src.research import mnq_fomcc as F  # noqa: E402
from src.research.experiment_registry import read_registry, record_spec_experiment_outcome, register_experiment  # noqa: E402

OUT = ROOT / "reports/research/mnq_fomcc_v1"
SOURCE = "scripts/research/mnq_fomcc.py"
ID = "TF-MNQ-FOMCC-v1"
APPROVAL, BINDING, RESULT_EVENT, VERIFY_EVENT = (f"{ID}-APPROVAL-1", f"{ID}-BINDING-1", f"{ID}-RUN-1", f"{ID}-INDEPENDENT-CHECK-1")
IMPLEMENTATION = ("src/research/mnq_fomcc.py", "scripts/research/mnq_fomcc.py", "tests/test_mnq_fomcc.py",
                  "docs/research/mnq_fomc_cycle/FOMC_CALENDAR_v1.json", "src/research/mnq_imom.py",
                  "src/paper_execution/runner.py", "src/paper_execution/c1_policy.py", "src/paper_execution/report.py",
                  "src/paper_execution/forward_stats.py", "src/paper_execution/topstep_rules.py", "src/paper_execution/profiles.py",
                  "src/backtest/replay_engine.py", "src/research/c1_hist_b.py", "scripts/research/c1_hist_b.py")


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def registrations(spec: dict) -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in spec["trials"]]


def register() -> int:
    spec, spec_sha = F.load_spec(F.SPEC)
    approval = spec.get("approval") or {}
    if not approval.get("owner"):
        raise SystemExit("refused: the spec has no recorded owner approval (spec.approval.owner)")
    from zoneinfo import ZoneInfo
    if datetime.now(ZoneInfo("America/New_York")).date().isoformat() < approval.get("not_before", ""):
        raise SystemExit(f"refused: approved for registration on or after {approval['not_before']} (daily trial guideline)")
    if registrations(spec):
        raise SystemExit(f"refused: {ID} trials are already registered")
    events.record("research_decision", APPROVAL, {
        "approved": approval["owner"], "spec": "docs/research/mnq_fomc_cycle/SPEC_v1.json", "spec_sha256": spec_sha,
        "calendar_sha256": sha(F.CALENDAR), "trials": sorted(spec["trials"]), "data_class": spec["data"]["stage_E"]["class"],
        "no_price_data_opened_before": True}, source=SOURCE)
    stamp = now()
    for trial, t in sorted(spec["trials"].items()):
        run = spec["runs"][t["run"]]
        ok = register_experiment(
            hypothesis=spec["hypothesis"], strategy_id=trial, spec_sha256=spec_sha,
            parameters={"run": t["run"], "role": t["role"], "strategy": run["strategy"], "layer": run["layer"],
                        "slip_ticks": run["slip"], "reward": t["reward"]},
            instrument="MNQ (NQ bars)", timeframe="1m", partition="development_reused_window_2019-06-04_2022-10-21",
            status="REGISTERED", timestamp=stamp, source=SOURCE)
        print(("registered " if ok else "already present ") + trial)
    return 0


def bound() -> tuple[dict, str, dict]:
    spec, spec_sha = F.load_spec(F.SPEC)
    regs = registrations(spec)
    if len(regs) != len(spec["trials"]) or any(r["spec_sha256"] != spec_sha for r in regs):
        raise SystemExit("refused: the registrations bound to this spec are not all present")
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
    spec, spec_sha = F.load_spec(F.SPEC)
    if len(registrations(spec)) != len(spec["trials"]):
        raise SystemExit("refused: register first")
    if events.find("research_decision", BINDING):
        raise SystemExit("refused: the binding is written once")
    e = spec["data"]["stage_E"]
    if sha(ROOT / e["binding"]) != e["binding_sha256"]:
        raise SystemExit("refused: Candidate B's ADMISSION_v2 differs from the spec")
    events.record("research_decision", BINDING, {
        "spec_sha256": spec_sha, "implementation": {p: sha(ROOT / p) for p in IMPLEMENTATION}, "runtime": environment.runtime(),
        "window": {"binding": e["binding"], "binding_sha256": e["binding_sha256"], "canonical_bars_sha256": e["canonical_bars_sha256"],
                   "class": e["class"]},
        "label": "Binding written before any outcome. Nothing here is a strategy result."}, source=SOURCE)
    print("bound")
    return 0


def _bars(spec: dict):
    bspec, _ = B.load_spec()
    cal = Bscript.calendar(bspec)
    admission = json.loads((ROOT / spec["data"]["stage_E"]["binding"]).read_text())
    raw = B.load_raw(Bscript.RAW, Bscript.SYMBOLS)
    adm = B.admit(raw, cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    if frame_sha != spec["data"]["stage_E"]["canonical_bars_sha256"] or adm["admitted"][bspec["warmup_sessions"]:] != admission["evaluation_sessions"]:
        raise SystemExit("refused: re-admitted bars differ from Candidate B's binding")
    calendar = tr.Calendar(cal["source"], early_close={datetime.fromisoformat(d).date(): datetime.strptime(t, "%H:%M").time()
                                                       for d, t in cal["early_close"].items()})
    return frame, frame_sha, admission["evaluation_sessions"], calendar


def run() -> int:
    spec, spec_sha, binding = bound()
    if events.find("research_decision", RESULT_EVENT):
        raise SystemExit("refused: the run has already happened (one run only)")
    frame, frame_sha, evaluation, calendar = _bars(spec)
    days = F.statement_days()
    out = OUT / "run"
    out.mkdir(parents=True, exist_ok=False)
    reports = F.run_stage(out, market="MNQ", data=minute_frame(frame, "NQ"), spec=spec, spec_sha=spec_sha, calendar=calendar,
                          evaluation=evaluation, days=days,
                          feed={"kind": "development_reused_window", "product": "NQ", "source": "Databento GLBX.MDP3",
                                "spec_sha256": spec_sha, "canonical_bars_sha256": frame_sha, "binding": BINDING})
    result = F.evaluate(spec, reports, evaluation)
    desc = F.descriptive(spec, reports, evaluation, "E")
    contrast = F.per_session_contrast(spec, reports, evaluation, days)
    body = {"id": ID, "class": spec["data"]["stage_E"]["class"], "spec_sha256": spec_sha, "canonical_bars_sha256": frame_sha,
            "evaluation_sessions": len(evaluation), "verdict": result["verdict"], "label": result["label"],
            "primary_trades": result["primary_trades"], "H1": result["H1_mean_net_r"], "H2": result["H2_vs_control"],
            "H3": result["H3_stress"], "holm_adjusted_p": result["holm_adjusted_p"], "contrast": contrast, "descriptive": desc,
            "status": "UNVERIFIED until the independent rebuild matches", "written_at": now()}
    (out / "RESULT.json").write_text(json.dumps(body, indent=1, default=str) + "\n")
    for trial, d in desc.items():
        record_spec_experiment_outcome(strategy_id=trial, spec_sha256=spec_sha, status="EXECUTED_DEVELOPMENT_REUSED",
                                       source=SOURCE, recorded_at=now(), outcome={**d, "result_sha256": sha(out / "RESULT.json")})
    events.record("research_decision", RESULT_EVENT, {"result_sha256": sha(out / "RESULT.json"), "verdict": result["verdict"],
                                                      "primary_trades": result["primary_trades"], "contrast": contrast,
                                                      "status": "UNVERIFIED: independent rebuild pending"}, source=SOURCE)
    print(json.dumps({k: body[k] for k in ("verdict", "label", "primary_trades", "H1", "H2", "H3", "contrast")}, indent=1, default=str))
    return 0


def verify() -> int:
    """Plain pandas on the canonical bars: classify sessions, take the 09:30-09:31 close -> 15:54-15:55 close move,
    compare EVEN with ODD (frictionless, MNQ $2 a point). Independent of the paper engine."""
    import numpy as np

    spec, spec_sha, _ = bound()
    if not events.find("research_decision", RESULT_EVENT):
        raise SystemExit("refused: run first")
    if events.find("research_decision", VERIFY_EVENT):
        raise SystemExit("refused: the independent check is written once")
    frame, frame_sha, evaluation, _ = _bars(spec)
    days = F.statement_days()
    import pandas as pd

    f = frame[["window_start", "close", "session_end_date"]].copy()
    et = pd.to_datetime(f["window_start"], utc=True).dt.tz_convert("America/New_York")
    f["et_minute"] = et.dt.hour * 60 + et.dt.minute
    f["session"] = f["session_end_date"].astype(str).str[:10]
    entry = f[f["et_minute"] == F.SIGNAL_MINUTE].groupby("session")["close"].first()
    exit_ = f[f["et_minute"] == spec["strategy"]["flat_et_minute"] - 1].groupby("session")["close"].first()
    out = {"canonical_bars_sha256": frame_sha}
    for arm in ("EVEN", "ODD"):
        sessions = [s for s in evaluation if F.arm_of_session(s, days) == arm]
        pts = [float(exit_[s] - entry[s]) for s in sessions if s in entry.index and s in exit_.index]
        out[arm] = {"sessions": len(sessions), "measured": len(pts), "mean_points": float(np.mean(pts)) if pts else None,
                    "mean_usd_frictionless": float(np.mean(pts)) * 2.0 if pts else None}
    out["even_minus_odd_usd_frictionless"] = (out["EVEN"]["mean_usd_frictionless"] or 0) - (out["ODD"]["mean_usd_frictionless"] or 0)
    (OUT / "INDEPENDENT_CHECK.json").write_text(json.dumps(out, indent=1) + "\n")
    events.record("research_decision", VERIFY_EVENT, {**out, "check_sha256": sha(OUT / "INDEPENDENT_CHECK.json")}, source=SOURCE)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    steps = {"register": register, "bind": bind, "run": run, "verify": verify}
    if step not in steps:
        raise SystemExit("usage: register|bind|run|verify")
    raise SystemExit(steps[step]())
