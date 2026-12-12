#!/usr/bin/env python3
"""MNQ-C1 forward protocol v2: extend the bound calendar to 2028-11-30, register v2, supersede v1 unevaluated.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v2.py --prepare     # write calendar + protocol
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v2.py               # PREVIEW: checks, rows
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/amend_c1_forward_v2.py --approved "owner text"

--prepare writes, once and deterministically, the v2 calendar (v1's 298 sessions unchanged, then 2028-01-03 to
2028-11-30 by v1's NYSE rule) and docs/research/c1_forward/FORWARD_PROTOCOL_v2.json (v1's protocol with the amendment
recorded). The preview then checks everything and prints the exact rows, writing nothing. With --approved, it:
  1. appends research_decision TF-PAPER-MNQ-C1-v1-SUPERSEDED-1 (why, what changed, what did not, the approval);
  2. appends six experiment_registration rows under group TF-PAPER-MNQ-C1-v2, binding the v2 protocol's sha256;
  3. writes reports/paper/forward/TF-PAPER-MNQ-C1-v2/FORWARD_CONFIG.json (forward_versions.init_config_v2).
Refuses if v1 has processed anything, if any evaluation session is admitted, if v2 is already registered, or if a
pinned source, the runtime or v1's calendar no longer match.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forward_eod import forward_sessions  # noqa: E402

from src.backtest.gold.registry_events import find, record  # noqa: E402  (the registry's generic decision writer)
from src.paper_execution import environment, forward, health  # noqa: E402
from src.paper_execution import forward_versions as fv  # noqa: E402
from src.research.experiment_registry import read_registry, register_experiment  # noqa: E402

V1_PROTOCOL, V2_PROTOCOL = fv.PROTOCOLS[fv.V1], fv.PROTOCOLS[fv.V2]
V1_DIR, V2_DIR = fv.folder(fv.V1), fv.folder(fv.V2)
V1_CALENDAR = ROOT / "configs/calendars/cme_equity_rth_forward_2026-10-26_2027-12-31_approved_v1.json"
V2_CALENDAR = ROOT / "configs/calendars/cme_equity_rth_forward_2026-10-26_2028-11-30_approved_v2.json"
END = "2028-11-30"
DECISION = "TF-PAPER-MNQ-C1-v1-SUPERSEDED-1"
SEED = 20261110
OWNER_TEXT = "Amend as v2"
QUESTION = "For F3, should I amend the calendar to 2028-11 as protocol v2, or end the evaluation on 2027-12-31?"
# NYSE Holidays & Trading Hours (https://www.nyse.com/trade/hours-calendars), retrieved 2026-11-10. The same page's
# 2026 and 2027 dates equal v1's calendar exactly. 2028-01-01 is a Saturday: NYSE observes no New Year's holiday.
NYSE_2028_FULL = ["2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04", "2028-09-04",
                  "2028-11-23"]
NYSE_2028_EARLY = ["2028-07-03", "2028-11-24"]


def rel(p: Path) -> str:
    return str(Path(p).relative_to(ROOT))


def weekdays(start: str, end: str) -> list[str]:
    d, out = date.fromisoformat(start), []
    while d <= date.fromisoformat(end):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def build_calendar(v1: dict) -> dict:
    last = v1["scheduled_sessions"][-1]
    start = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    added = [d for d in weekdays(start, END) if d not in NYSE_2028_FULL]
    early = {**v1["early_close"], **{d: "12:00" for d in NYSE_2028_EARLY}}
    return {
        "source": ("v2 for the owner-approved protocol amendment: NYSE Holidays & Trading Hours "
                   "(https://www.nyse.com/trade/hours-calendars), retrieved 2026-11-10, whose 2026 and 2027 dates equal "
                   "v1's exactly. Same rule as v1: weekdays minus NYSE full-day holidays; NYSE 1:00 pm ET early closes "
                   "kept as scheduled sessions with a 12:00 CT close (never admitted, being incomplete). Sessions "
                   f"{v1['scheduled_sessions'][0]} to {last} are v1's, unchanged; {added[0]} to {END} are added. "
                   "2028-01-01 falls on a Saturday and NYSE observes no New Year's Day holiday."),
        "basis": v1["basis"],
        "nyse_full_holidays": v1["nyse_full_holidays"] + NYSE_2028_FULL,
        "early_close": early,
        "status": "OWNER_APPROVED",
        "approval": {"text": (f"Owner approval 2026-11-10 in Claude Code: '{OWNER_TEXT}', answering '{QUESTION}'. The "
                              "owner approved extending the calendar; Claude took the 2028 dates from the NYSE page "
                              "above and the owner did not review each date"), "at": "2026-11-10"},
        "extends": {"file": rel(V1_CALENDAR), "sha256": forward.sha(V1_CALENDAR),
                    "sessions": len(v1["scheduled_sessions"]), "prefix_unchanged": True},
        "scheduled_sessions": v1["scheduled_sessions"] + added,
    }


def build_protocol(v1_spec: dict, calendar: dict, v1_regs: dict) -> dict:
    days = calendar["scheduled_sessions"]
    follows = {d: days[days.index(d) + 1] for d in calendar["early_close"] if days.index(d) + 1 < len(days)}
    amendment = {
        "decided": "2026-11-10", "by": "owner", "choice": OWNER_TEXT, "question": QUESTION,
        "finding": ("docs/research/c1_forward/OPERATIONAL_READINESS.md F3: v1's bound calendar ends 2027-12-31, but "
                    "the evaluation's own limit is 24 months (forward_stats.MAX_MONTHS); after 2027-12-31 every daily "
                    "run refuses, and at the development trade rate about 150 primary trades would arrive by then "
                    "against the 250 a verdict needs"),
        "changes": {"calendar": (f"ends {END} instead of 2027-12-31: v1's {calendar['extends']['sessions']} sessions "
                                 f"unchanged, then {len(days) - calendar['extends']['sessions']} sessions to {END} by "
                                 "the same NYSE rule"),
                    "group": fv.V2, "boundary": "the latest v2 registration time (v1's rule, applied to v2)"},
        "unchanged": ("strategy, frozen decision rules, execution model, costs, account, the six trials and their "
                      "roles, control seed and spec, the 20-session warm-up, the feed (NQ bars with MNQ economics), "
                      "every evaluation rule and threshold, the 14 pinned sources and the runtime"),
        "timing": ("decided and registered before any evaluation session was admitted: 10 of 20 warm-up sessions "
                   "(2026-10-26 to 2026-11-06), none collected after v1's boundary, no journal written"),
        "verdict_month": ("forward_stats labels the evaluation DURATION_EXHAUSTED from the first evaluation session "
                          "24 calendar months after the first one. The first is expected 2026-11-23, so the limit "
                          "falls in 2028-11, which this calendar covers. It would not if the first evaluation session "
                          "slipped into 2026-12; the health gate's calendar_coverage check watches for that"),
        "claude_judgements": [
            f"end date {END}: the last scheduled session of 2028-11, read from the owner's '2028-11'",
            "the six trial names are kept and the group carries the version, because the pinned engine names the "
            "trials; v2's registrations are told apart from v1's by group and spec_sha256",
            "v1's six registrations are withdrawn unevaluated and v2's replace them one for one, so the forward "
            "evaluation stays six trials with one verdict; the registry still counts all twelve rows",
        ],
    }
    spec = {}
    for key, value in v1_spec.items():
        spec[key] = value
        if key == "prepared":
            spec.update({"version": 2, "amendment": amendment,
                         "supersedes": {"group": fv.V1, "protocol_file": rel(V1_PROTOCOL),
                                        "protocol_sha256": forward.sha(V1_PROTOCOL),
                                        "experiment_ids": {t: r["experiment_id"] for t, r in sorted(v1_regs.items())},
                                        "registered_at": max(r["recorded_at"] for r in v1_regs.values()),
                                        "config_file": rel(V1_DIR / "FORWARD_CONFIG.json"),
                                        "config_sha256": forward.sha(V1_DIR / "FORWARD_CONFIG.json")},
                         "calendar": {"file": rel(V2_CALENDAR), "sha256": forward.sha(V2_CALENDAR), "first": days[0],
                                      "last": days[-1], "sessions": len(days)}})
    spec.update({
        "group": fv.V2,
        "status": ("PROTOCOL_v2: an amendment of TF-PAPER-MNQ-C1-v1, written before registration. Registered once "
                   "six TF-PAPER-MNQ-C1-v2 experiment_registration rows bind this file's sha256"),
        "prepared": "2026-11-10",
        "boundary": ("latest registration time of the six TF-PAPER-MNQ-C1-v2 trials; sessions must be collected after "
                     "it and dated after it"),
        "known_deviations": [{
            "what": "early-close sessions are never admitted",
            "cause": "the collector's admission policy v2 requires 390 regular-hours minutes",
            "sessions": sorted(calendar["early_close"]),
            "next_sessions_without_prior_levels": [follows[d] for d in sorted(follows)],
            "effect": ("C1 cannot trade an early-close day, and the next scheduled session has no prior-session "
                       "levels, so it cannot signal either. Development included early-close sessions"),
            "decision": "disclosed, not changed: changing admission would change the collector's registered study",
        }],
    })
    return spec


def checks(rows: list[dict]) -> tuple[list[str], dict]:
    problems = []
    v1_regs = fv.registrations(rows, fv.V1)
    if set(v1_regs) != set(forward.TRIALS):
        problems.append(f"v1 is not fully registered: {sorted(set(forward.TRIALS) - set(v1_regs))}")
    if any(r["spec_sha256"] != forward.sha(V1_PROTOCOL) for r in v1_regs.values()):
        problems.append("v1's registrations do not bind FORWARD_PROTOCOL.json as it is now")
    processed = [n for n in ("evaluation.json", "PROCESSING_LOG.jsonl", "c1_s1", "c1_s3", "control_s1")
                 if (V1_DIR / n).exists()]
    if processed:
        problems.append(f"v1 has processed data ({processed}): an amendment now could follow an outcome")
    v1_config = json.loads((V1_DIR / "FORWARD_CONFIG.json").read_text())
    evidence = [json.loads(x) for x in health.EVIDENCE.read_text().splitlines()] if health.EVIDENCE.exists() else []
    stage = health.stage(evidence, v1_config)
    if not stage["waiting_for_evaluation"]:
        problems.append(f"evaluation sessions are admitted already: {stage['evaluable']}")
    sessions = forward_sessions("NQ")
    boundary = datetime.fromisoformat(v1_config["evaluation_boundary"])
    late = [s["session"] for s in sessions if datetime.fromisoformat(s["recorded_at"]) > boundary]
    if late:
        problems.append(f"sessions collected after v1's boundary {late}: the v2 protocol's timing statement would be false")
    changed = [p for p, h in v1_config["sources"].items() if forward.sha(ROOT / p) != h]
    if changed:
        problems.append(f"pinned sources changed since v1: {changed}")
    problems += [f"runtime: {p}" for p in environment.problems(strict=True)]
    if health.KILL.exists():
        problems.append(f"global kill present: {health.KILL}")
    state = {"v1_registrations": {t: r["experiment_id"] for t, r in sorted(v1_regs.items())},
             "admitted_sessions": stage["admitted"], "latest_admitted": max((s["session"] for s in sessions), default=None),
             "collected_after_v1_boundary": late, "evaluable": stage["evaluable"]}
    if not (V2_CALENDAR.exists() and V2_PROTOCOL.exists()):
        problems.append("run --prepare first: the v2 calendar or protocol is missing")
        return problems, state
    v1_cal, v2_cal = forward.load_calendar(V1_CALENDAR), forward.load_calendar(V2_CALENDAR)
    problems += fv.extension_problems(v1_cal, v2_cal)
    if v2_cal["scheduled_sessions"][-1] != END:
        problems.append(f"the v2 calendar ends {v2_cal['scheduled_sessions'][-1]}, not {END}")
    if v1_cal["sha256"] != v1_config["calendar"]["sha256"]:
        problems.append("v1's calendar file no longer matches v1's protocol")
    missing = sorted({s["session"] for s in sessions} - set(v2_cal["scheduled_sessions"]))
    if missing:
        problems.append(f"the v2 calendar lacks collected sessions {missing}")
    spec = json.loads(V2_PROTOCOL.read_text())
    if spec != build_protocol(json.loads(V1_PROTOCOL.read_text()), json.loads(V2_CALENDAR.read_text()), v1_regs):
        problems.append("FORWARD_PROTOCOL_v2.json differs from what --prepare builds from v1 and the v2 calendar")
    if spec["sources_sha256"] != v1_config["sources"]:
        problems.append("the v2 protocol's pinned sources differ from v1's")
    state.update({"v2_calendar": {"file": rel(V2_CALENDAR), "sha256": v2_cal["sha256"],
                                  "sessions": len(v2_cal["scheduled_sessions"]),
                                  "added": len(v2_cal["scheduled_sessions"]) - len(v1_cal["scheduled_sessions"]),
                                  "last": v2_cal["scheduled_sessions"][-1]},
                  "v2_protocol": {"file": rel(V2_PROTOCOL), "sha256": forward.sha(V2_PROTOCOL)}})
    return problems, state


def decision_payload(state: dict, approved: str) -> dict:
    return {"instrument": "MNQ (NQ bars)", "approved": approved,
            "superseded": f"{fv.V1}: six registrations {state['v1_registrations']}",
            "by": f"{fv.V2} ({state['v2_protocol']['file']}, sha256 {state['v2_protocol']['sha256']})",
            "reason": ("v1's bound calendar ends 2027-12-31, short of the evaluation's 24-month limit; after that date "
                       "every daily run refuses (docs/research/c1_forward/OPERATIONAL_READINESS.md, F3)"),
            "change": (f"calendar extended to {END}: v1's sessions unchanged, {state['v2_calendar']['added']} added "
                       f"({state['v2_calendar']['file']}, sha256 {state['v2_calendar']['sha256']}); group renamed"),
            "unchanged": "strategy, rules, execution, costs, trials and roles, seed, warm-up, feed, evaluation rules, "
                         "pinned sources and runtime",
            "v1_output": (f"None: v1 wrote no journal, evaluation or processing log. {state['admitted_sessions']} of 20 "
                          f"warm-up sessions admitted (latest {state['latest_admitted']}), none collected after v1's "
                          "boundary, no evaluation session"),
            "trial_count": ("Claude's judgement, disclosed: v1's six are withdrawn unevaluated and v2's six replace "
                            "them one for one, so the forward evaluation remains six trials with one verdict. The "
                            "registry keeps and counts all twelve registration rows")}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--prepare", action="store_true")
    p.add_argument("--approved")
    a = p.parse_args()
    rows = read_registry()
    if a.prepare:
        if V2_CALENDAR.exists() or V2_PROTOCOL.exists():
            raise SystemExit("refused: the v2 calendar or protocol exists already (each is written once)")
        problems, _ = checks(rows)
        problems = [x for x in problems if not x.startswith("run --prepare first")]
        if problems:
            raise SystemExit("refused: " + "; ".join(problems))
        V2_CALENDAR.write_text(json.dumps(build_calendar(json.loads(V1_CALENDAR.read_text())), indent=2) + "\n")
        spec = build_protocol(json.loads(V1_PROTOCOL.read_text()), json.loads(V2_CALENDAR.read_text()),
                              fv.registrations(rows, fv.V1))
        V2_PROTOCOL.write_text(json.dumps(spec, indent=2) + "\n")
        print(json.dumps({"written": [rel(V2_CALENDAR), rel(V2_PROTOCOL)]}, indent=2))
        return 0
    v2_regs = fv.registrations(rows, fv.V2)
    if v2_regs and set(v2_regs) != set(forward.TRIALS):
        raise SystemExit(f"refused: v2 is partly registered ({sorted(v2_regs)}); inspect the registry")
    problems, state = checks(rows) if not v2_regs else ([], {})
    if problems:
        raise SystemExit("refused: " + "; ".join(problems))
    now = datetime.now(timezone.utc).isoformat()
    spec = json.loads(V2_PROTOCOL.read_text())
    regs = []
    for trial, (run, reward) in forward.TRIALS.items():
        role = spec["trials"][trial]["role"]
        regs.append(dict(
            hypothesis=("MNQ-C1 (frozen rule and decision policy, resting-limit v2, research costs) on forward NQ bars "
                        f"has positive mean net R per trade; this trial is the {role} arm ({reward}R, "
                        f"{forward.RUNS[run]['slip']} tick). Verdict by forward_stats: SUPPORTED_EDGE, "
                        "NO_SUPPORTED_EDGE or INSUFFICIENT_EVIDENCE at 250 primary trades or 24 months. Protocol v2 "
                        f"(calendar to {END}) replaces the unevaluated v1 registration of this trial."),
            strategy_id=trial, spec_sha256=forward.sha(V2_PROTOCOL),
            parameters={"group": fv.V2, "run": run, "reward": str(reward), "slippage_ticks": forward.RUNS[run]["slip"],
                        "role": role, "feed_product": "NQ", "economics": "MNQ", "control_seed": SEED,
                        "calendar_file": rel(V2_CALENDAR), "calendar_sha256": forward.sha(V2_CALENDAR),
                        "protocol_file": rel(V2_PROTOCOL), "protocol_version": 2, "supersedes_group": fv.V1,
                        "warmup_sessions": forward.WARMUP_SESSIONS, "evaluation": spec["evaluation"]["support_rule"]},
            instrument="MNQ (NQ bars)", timeframe="5m signals, 1m resting-limit v2 execution, 09:30-16:00 ET",
            partition="prospective_forward_after_registration", status="REGISTERED_PROSPECTIVE", timestamp=now,
            source=rel(V2_PROTOCOL)))
    preview = {"mode": "WRITE" if a.approved else "PREVIEW (nothing written)", "timestamp": now, "state": state,
               "decision": DECISION, "registrations": [{"strategy_id": r["strategy_id"], "group": fv.V2,
                                                         "role": r["parameters"]["role"]} for r in regs],
               "config": rel(V2_DIR / "FORWARD_CONFIG.json")}
    if not v2_regs:
        print(json.dumps(preview, indent=2))
    if not a.approved:
        return 0
    if not v2_regs:
        if find("research_decision", DECISION):
            raise SystemExit(f"refused: {DECISION} exists but v2 is not registered; inspect the registry")
        record("research_decision", DECISION, decision_payload(state, a.approved), source=rel(Path(__file__)))
        for r in regs:
            if not register_experiment(**r):
                raise SystemExit(f"refused by the registry: {r['strategy_id']}")
    path = fv.init_config_v2(V2_DIR, registry_rows=read_registry(), calendar_path=V2_CALENDAR, v1_dir=V1_DIR,
                             protocol_path=V2_PROTOCOL, seed=SEED, approved=a.approved)
    config = json.loads(path.read_text())
    print(json.dumps({"written": rel(path), "evaluation_boundary": config["evaluation_boundary"],
                      "calendar_sha256": config["calendar"]["sha256"], "protocol_sha256": config["protocol"]["sha256"]},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
