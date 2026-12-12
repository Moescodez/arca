#!/usr/bin/env python3
"""MNQ-C1 forward protocol v3: v2 plus the journal-only control repair; register v3, supersede v2 unevaluated.

Runs only in a tree where deploy/c1_forward_v3/ is applied (forward.py pins src/paper_execution/control_journal_repair.py).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v3.py --prepare   # write FORWARD_PROTOCOL_v3.json
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v3.py             # PREVIEW: checks + exact rows
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v3.py --approved "owner text"

With --approved it appends research_decision TF-PAPER-MNQ-C1-v2-SUPERSEDED-1, six experiment_registration rows under
group TF-PAPER-MNQ-C1-v3 binding the v3 protocol's sha256, and writes reports/paper/forward/TF-PAPER-MNQ-C1-v3/
FORWARD_CONFIG.json. Refuses if v2 has processed anything, if an evaluation session is admitted, if v3 is already
registered, or if anything but forward.py and the repair module differs from v2's pins. The C1 strategy, its arms,
sizing, the trailing floor, calendar, seed, feed and every evaluation rule are v2's.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.backtest.gold.registry_events import find, record  # noqa: E402
from src.paper_execution import environment, forward, health  # noqa: E402
from src.paper_execution import forward_versions as fv  # noqa: E402
from src.research.experiment_registry import read_registry, register_experiment  # noqa: E402

if getattr(fv, "V3", None) is None or "src/paper_execution/control_journal_repair.py" not in forward.SOURCES:
    raise SystemExit("refused: deploy/c1_forward_v3 is not applied in this tree")

V2_PROTOCOL, V3_PROTOCOL = fv.PROTOCOLS[fv.V2], fv.PROTOCOLS[fv.V3]
V2_DIR, V3_DIR = fv.folder(fv.V2), fv.folder(fv.V3)
DECISION = "TF-PAPER-MNQ-C1-v2-SUPERSEDED-1"
SEED = 20261110
CHOICE = "Select C1 V3-1 Option A in principle"


def rel(p: Path) -> str:
    return str(Path(p).relative_to(ROOT))


def build_protocol(v2_spec: dict, v2_regs: dict) -> dict:
    sources = {p: forward.sha(ROOT / p) for p in forward.SOURCES}
    changed = sorted(p for p in sources if sources[p] != v2_spec["sources_sha256"].get(p))
    amendment = {
        "decided": "2026-11-20", "by": "owner",
        "choice": f"{CHOICE} (ARCA OPERATIONAL ACTIVATION DECISION); registration only after final review of these rows",
        "finding": ("TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1: the pinned runner journals each FILTERED candidate of "
                    "a minute under one id; with 3+ control draws on one bar whose records differ, the journal refuses "
                    "the second. In forward v2 control_s1 runs last, so the C1 journals would keep growing but "
                    "evaluation.json and the daily report would stop every day"),
        "changes": {"control_journal": ("control_s1's strategy is wrapped in src/paper_execution/control_journal_repair."
                                        "OneFilteredRecordPerBar: a bar's unique FILTERED payloads are forwarded, one "
                                        "unchanged, several as one combined record; the control's return value (the only "
                                        "thing that trades) is untouched"),
                    "pinned_sources_changed_or_added": changed, "group": fv.V3,
                    "boundary": "the latest v3 registration time (v2's rule, applied to v3)"},
        "unchanged": ("the C1 strategy and its arms, decision rules, sizing, the $250 risk cap and $2,000 trailing floor, "
                      "execution model, costs, the bound calendar (v2's file), the six trials and roles, control seed and "
                      "spec, the 20-session warm-up, the feed, every evaluation rule and threshold, and the runtime"),
        "timing": ("decided and to be registered before any evaluation session is processed: v2 has written no journal, "
                   "evaluation or processing log; the first evaluation session stays 2026-11-23 only if v3 is "
                   "registered on or before 2026-11-22 ET (evaluation sessions must be dated after the boundary)"),
        "claude_judgements": [
            "the repair is the Candidate B wrapper, copied into the paper engine so it does not import research code",
            "v2's six registrations are withdrawn unevaluated and v3's six replace them one for one; the forward "
            "evaluation remains six trials with one verdict, and the registry keeps all eighteen rows",
        ],
    }
    spec = {}
    for key, value in v2_spec.items():
        spec[key] = value
        if key == "prepared":
            spec.update({"version": 3, "amendment": amendment,
                         "supersedes": {"group": fv.V2, "protocol_file": rel(V2_PROTOCOL),
                                        "protocol_sha256": forward.sha(V2_PROTOCOL),
                                        "experiment_ids": {t: r["experiment_id"] for t, r in sorted(v2_regs.items())},
                                        "registered_at": max(r["recorded_at"] for r in v2_regs.values()),
                                        "config_file": rel(V2_DIR / "FORWARD_CONFIG.json"),
                                        "config_sha256": forward.sha(V2_DIR / "FORWARD_CONFIG.json")}})
    spec.update({"group": fv.V3, "sources_sha256": sources, "prepared": "2026-11-20",
                 "status": ("PROTOCOL_v3: an amendment of TF-PAPER-MNQ-C1-v2, written before registration. Registered "
                            "once six TF-PAPER-MNQ-C1-v3 experiment_registration rows bind this file's sha256"),
                 "boundary": ("latest registration time of the six TF-PAPER-MNQ-C1-v3 trials; sessions must be "
                              "collected after it and dated after it")})
    return spec


def checks(rows: list[dict]) -> tuple[list[str], dict]:
    problems = []
    v2_regs = fv.registrations(rows, fv.V2)
    if set(v2_regs) != set(forward.TRIALS):
        problems.append(f"v2 is not fully registered: {sorted(set(forward.TRIALS) - set(v2_regs))}")
    if any(r["spec_sha256"] != forward.sha(V2_PROTOCOL) for r in v2_regs.values()):
        problems.append("v2's registrations do not bind FORWARD_PROTOCOL_v2.json as it is now")
    processed = [n for n in ("evaluation.json", "PROCESSING_LOG.jsonl", "c1_s1", "c1_s3", "control_s1") if (V2_DIR / n).exists()]
    if processed:
        problems.append(f"v2 has processed data ({processed}): an amendment now could follow an outcome")
    v2_config = json.loads((V2_DIR / "FORWARD_CONFIG.json").read_text())
    evidence = [json.loads(x) for x in health.EVIDENCE.read_text().splitlines()] if health.EVIDENCE.exists() else []
    stage = health.stage(evidence, v2_config)
    if not stage["waiting_for_evaluation"]:
        problems.append(f"evaluation sessions are admitted already: {stage['evaluable']}")
    changed = sorted(p for p in set(forward.SOURCES) | set(v2_config["sources"])
                     if forward.sha(ROOT / p) != v2_config["sources"].get(p))
    if any(p not in fv.V3_ALLOWED_SOURCE_CHANGES for p in changed):
        problems.append(f"pinned sources changed beyond the control repair: {changed}")
    problems += [f"runtime: {p}" for p in environment.problems(strict=True)]
    if health.KILL.exists():
        problems.append(f"global kill present: {health.KILL}")
    state = {"v2_registrations": {t: r["experiment_id"] for t, r in sorted(v2_regs.items())},
             "admitted_sessions": stage["admitted"], "evaluable": stage["evaluable"], "changed_sources": changed}
    if not V3_PROTOCOL.exists():
        problems.append("run --prepare first: FORWARD_PROTOCOL_v3.json is missing")
        return problems, state
    spec = json.loads(V3_PROTOCOL.read_text())
    if spec != build_protocol(json.loads(V2_PROTOCOL.read_text()), v2_regs):
        problems.append("FORWARD_PROTOCOL_v3.json differs from what --prepare builds from v2 and the applied sources")
    state["v3_protocol"] = {"file": rel(V3_PROTOCOL), "sha256": forward.sha(V3_PROTOCOL)}
    return problems, state


def registration_rows(spec: dict, now: str) -> list[dict]:
    regs = []
    for trial, (run, reward) in forward.TRIALS.items():
        role = spec["trials"][trial]["role"]
        regs.append(dict(
            hypothesis=("MNQ-C1 (frozen rule and decision policy, resting-limit v2, research costs) on forward NQ bars "
                        f"has positive mean net R per trade; this trial is the {role} arm ({reward}R, "
                        f"{forward.RUNS[run]['slip']} tick). Verdict by forward_stats: SUPPORTED_EDGE, NO_SUPPORTED_EDGE or "
                        "INSUFFICIENT_EVIDENCE at 250 primary trades or 24 months. Protocol v3 (v2 plus a journal-only "
                        "control repair) replaces the unevaluated v2 registration of this trial."),
            strategy_id=trial, spec_sha256=forward.sha(V3_PROTOCOL),
            parameters={"group": fv.V3, "run": run, "reward": str(reward), "slippage_ticks": forward.RUNS[run]["slip"],
                        "role": role, "feed_product": "NQ", "economics": "MNQ", "control_seed": SEED,
                        "calendar_file": spec["calendar"]["file"], "calendar_sha256": spec["calendar"]["sha256"],
                        "protocol_file": rel(V3_PROTOCOL), "protocol_version": 3, "supersedes_group": fv.V2,
                        "control_journal_repair": "one_filtered_record_per_bar_v1",
                        "warmup_sessions": forward.WARMUP_SESSIONS, "evaluation": spec["evaluation"]["support_rule"]},
            instrument="MNQ (NQ bars)", timeframe="5m signals, 1m resting-limit v2 execution, 09:30-16:00 ET",
            partition="prospective_forward_after_registration", status="REGISTERED_PROSPECTIVE", timestamp=now,
            source=rel(V3_PROTOCOL)))
    return regs


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--prepare", action="store_true")
    p.add_argument("--approved")
    a = p.parse_args()
    rows = read_registry()
    if a.prepare:
        if V3_PROTOCOL.exists():
            raise SystemExit("refused: FORWARD_PROTOCOL_v3.json exists already (written once)")
        problems, _ = checks(rows)
        problems = [x for x in problems if not x.startswith("run --prepare first")]
        if problems:
            raise SystemExit("refused: " + "; ".join(problems))
        V3_PROTOCOL.write_text(json.dumps(build_protocol(json.loads(V2_PROTOCOL.read_text()), fv.registrations(rows, fv.V2)),
                                          indent=2) + "\n")
        print(json.dumps({"written": rel(V3_PROTOCOL), "sha256": forward.sha(V3_PROTOCOL)}, indent=2))
        return 0
    v3_regs = fv.registrations(rows, fv.V3)
    if v3_regs:
        raise SystemExit(f"refused: v3 is already (partly) registered ({sorted(v3_regs)}); inspect the registry")
    problems, state = checks(rows)
    if problems:
        raise SystemExit("refused: " + "; ".join(problems))
    now = datetime.now(timezone.utc).isoformat()
    spec = json.loads(V3_PROTOCOL.read_text())
    regs = registration_rows(spec, now)
    decision = {"instrument": "MNQ (NQ bars)", "approved": a.approved or "PREVIEW",
                "superseded": f"{fv.V2}: six registrations {state['v2_registrations']}",
                "by": f"{fv.V3} ({state['v3_protocol']['file']}, sha256 {state['v3_protocol']['sha256']})",
                "reason": "the random control's journal collision (TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1) in pinned code",
                "change": "control_s1 wrapped in the journal-only repair; pinned sources changed or added: " + ", ".join(state["changed_sources"]),
                "unchanged": "C1 strategy and arms, rules, sizing, trailing floor, execution, costs, calendar, trials and roles, "
                             "seed, warm-up, feed, evaluation rules and runtime",
                "v2_output": (f"None: v2 wrote no journal, evaluation or processing log. {state['admitted_sessions']} warm-up "
                              "sessions admitted, no evaluation session")}
    print(json.dumps({"mode": "WRITE" if a.approved else "PREVIEW (nothing written)", "timestamp": now,
                      "research_decision": {"decision_id": DECISION, **decision},
                      "registrations": regs, "config": rel(V3_DIR / "FORWARD_CONFIG.json")}, indent=1, default=str))
    if not a.approved:
        return 0
    if find("research_decision", DECISION):
        raise SystemExit(f"refused: {DECISION} exists but v3 is not registered; inspect the registry")
    record("research_decision", DECISION, decision, source=rel(Path(__file__)))
    for r in regs:
        if not register_experiment(**r):
            raise SystemExit(f"refused by the registry: {r['strategy_id']}")
    path = fv.init_config_v3(V3_DIR, registry_rows=read_registry(), v2_dir=V2_DIR, protocol_path=V3_PROTOCOL,
                             seed=SEED, approved=a.approved)
    config = json.loads(path.read_text())
    print(json.dumps({"written": rel(path), "evaluation_boundary": config["evaluation_boundary"],
                      "protocol_sha256": config["protocol"]["sha256"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
