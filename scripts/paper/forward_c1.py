#!/usr/bin/env python3
"""MNQ-C1 forward paper, end of day: the six trials in `src/paper_execution/forward.py`. Offline; no broker, no orders.

    --plan      read-only readiness: registrations, protocol, calendar, runtime, sessions. Opens no prices.
    --init      write FORWARD_CONFIG.json once; refused unless all six trials are registered. Needs --calendar,
                --seed and --approved (the owner's approval text). This activates the forward evaluation.
    --run       rebuild every journal from the admitted sessions, verify it extends yesterday's, replace, report.
    --status    read-only operations view: collector freshness, protocol, kill switch, journals, evaluation label.
    --verify    independent check: hash chains, then a from-scratch rebuild elsewhere that must match byte for byte.
    --protocol  read-only: the registration-ready protocol, with every pinned source hash checked against the code.
    --group     which protocol folder (default: the active one, TF-PAPER-MNQ-C1-v2). v1 is superseded: read-only modes
                work on it, --run and --init refuse. v2's config is written by amend_c1_forward_v2.py, not --init.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/forward_c1.py --plan
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forward_eod import forward_sessions, load_raw  # noqa: E402

from src.paper_execution import environment, forward  # noqa: E402
from src.paper_execution import forward_versions as fv  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402
from src.research.prospective_futures_collector import _normalize  # noqa: E402

GROUP = fv.ACTIVE
OUT = fv.folder(GROUP)
KILL = ROOT / "data/paper/KILL"
COLLECTOR_STATE = ROOT / "data/futures/prospective/state.json"


def product() -> str:
    config = OUT / "FORWARD_CONFIG.json"
    return json.loads(config.read_text())["product"] if config.exists() else "NQ"


def expected_latest(today: date, scheduled: list[str] | None) -> str:
    """The latest session that should be complete by now: the previous weekday, or the bound calendar's."""
    if scheduled:
        past = [d for d in scheduled if d < today.isoformat()]
        return past[-1] if past else ""
    d = today - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def status() -> dict:
    """Read-only. Prints no secrets: only named fields of the collector's state file."""
    prod = product()
    rows = forward_sessions(prod)
    latest = max((r["session"] for r in rows), default=None)
    cal_path = OUT / "CALENDAR.json"
    scheduled = forward.load_calendar(cal_path)["scheduled_sessions"] if cal_path.exists() else None
    expected = expected_latest(datetime.now(ZoneInfo("America/New_York")).date(), scheduled)
    behind = sorted(d for d in (scheduled or []) if latest and latest < d <= expected) if scheduled else None
    state = {}
    if COLLECTOR_STATE.exists():
        raw = json.loads(COLLECTOR_STATE.read_text())
        state = {k: raw.get(k) for k in ("status", "target_session", "completed_at", "failed_at", "started_at")}
    out = {"product": prod, "collector_state": state, "latest_admitted_session": latest,
           "expected_latest_session": expected, "fresh": latest == expected,
           "sessions_behind": behind if behind is not None else ("unknown without a calendar" if latest != expected else []),
           "kill_switch": KILL.exists(), "protocol": (OUT / "FORWARD_CONFIG.json").exists(), "runs": {}}
    for run_name in forward.RUNS:
        journal = OUT / run_name / "journal.jsonl"
        report = OUT / run_name / "report.json"
        if not journal.exists():
            continue
        rep = json.loads(report.read_text()) if report.exists() else {}
        out["runs"][run_name] = {"journal_bytes": journal.stat().st_size,
                                 "sessions": next(iter(rep.get("sessions", {}).values()), {}),
                                 "arms": {k.rsplit(":", 1)[1]: {"trades": a["stats"]["trades"],
                                                                "net_usd": a["stats"]["net_cents"] / 100,
                                                                "halted": a["halted"]}
                                          for k, a in rep.get("arms", {}).items()}}
    evaluation = OUT / "evaluation.json"
    if evaluation.exists():
        out["evaluation_label"] = json.loads(evaluation.read_text())["label"]
    return out


def plan(calendar: str | None, prod: str) -> dict:
    regs = {t: r["recorded_at"] for t, r in fv.registrations(read_registry(), GROUP).items()}
    sessions = [s for s in forward_sessions(prod)]
    config = OUT / "FORWARD_CONFIG.json"
    missing = []
    if set(regs) != set(forward.TRIALS):
        missing.append(f"register {len(forward.TRIALS) - len(regs)} of 6 trials: {sorted(set(forward.TRIALS) - set(regs))}")
    if not config.exists():
        missing.append("write FORWARD_CONFIG.json after registration, with the owner's approval "
                       "(v1: --init; v2: scripts/paper/amend_c1_forward_v2.py)")
    cal = None
    if calendar:
        try:
            cal = forward.load_calendar(Path(calendar))
        except (forward.ForwardRefused, OSError, ValueError) as exc:
            missing.append(f"calendar unusable: {exc}")
    elif not config.exists():
        missing.append("bind a dated CME equity-index schedule covering the forward window (--calendar)")
    if cal:
        outside = sorted({s["session"] for s in sessions} - set(cal["scheduled_sessions"]))
        if outside:
            missing.append(f"calendar lacks collected sessions: {outside}")
    missing += [f"runtime: {p}" for p in environment.problems(strict=True)]
    if KILL.exists():
        missing.append(f"global kill present: {KILL}")
    boundary = max(regs.values()) if len(regs) == len(forward.TRIALS) else None
    after = [s["session"] for s in sessions if boundary and datetime.fromisoformat(s["recorded_at"]) > datetime.fromisoformat(boundary)]
    decision = json.loads(fv.PROTOCOLS[GROUP].read_text()).get("feed_decision", {})
    if prod == "NQ" and decision.get("choice") != "NQ bars now":
        missing.append("owner decision: NQ bars substitute for the native MNQ bars C1 was developed on "
                       "(see docs/research/c1_forward/DATA_READINESS.md); or enable MNQ collection first")
    elif not sessions:
        missing.append("no MNQ sessions collected: the collector does not collect MNQ yet")
    return {"group": GROUP, "superseded_by": fv.SUPERSEDED.get(GROUP), "product": prod, "trials": {t: regs.get(t, "NOT REGISTERED") for t in forward.TRIALS},
            "collected_sessions": len(sessions), "warmup_sessions_required": forward.WARMUP_SESSIONS,
            "sessions_after_boundary": after, "protocol": str(config.relative_to(ROOT)) if config.exists() else None,
            "runtime": environment.runtime(), "ready": not missing, "missing": missing}


def main() -> int:
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--init", action="store_true")
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--protocol", action="store_true")
    p.add_argument("--product", choices=sorted(forward.PRODUCTS), default=None,
                   help="feed bars: NQ (substitution) or MNQ (native); fixed at --init")
    p.add_argument("--calendar")
    p.add_argument("--seed", type=int)
    p.add_argument("--approved")
    p.add_argument("--group", choices=sorted(fv.PROTOCOLS), default=fv.ACTIVE)
    a = p.parse_args()
    global GROUP, OUT
    GROUP, OUT = a.group, fv.folder(a.group)
    try:
        if (a.run or a.init) and GROUP in fv.SUPERSEDED:
            raise forward.ForwardRefused(f"{GROUP} is superseded by {fv.SUPERSEDED[GROUP]} (never evaluated): "
                                         "read-only modes only")
        if a.init and GROUP != forward.GROUP:
            raise forward.ForwardRefused(f"{GROUP}'s protocol is written by scripts/paper/amend_c1_forward_v2.py")
        if a.plan:
            print(json.dumps(plan(a.calendar, a.product or product()), indent=2))
            return 0
        if a.protocol:
            spec = json.loads(fv.PROTOCOLS[GROUP].read_text())
            checks = {path: ("MATCH" if forward.sha(ROOT / path) == h else "CHANGED")
                      for path, h in spec["sources_sha256"].items()}
            print(json.dumps({"group": GROUP, "version": spec.get("version", 1), "status": spec["status"], "trials": spec["trials"], "evaluation": spec["evaluation"],
                              "sources": checks, "all_sources_match": all(v == "MATCH" for v in checks.values())},
                             indent=2))
            return 0 if all(v == "MATCH" for v in checks.values()) else 1
        if a.status:
            print(json.dumps(status(), indent=2, default=str))
            return 0
        if a.verify:
            result = forward.verify(OUT, sessions=forward_sessions(product()), load=load_raw, normalize=_normalize)
            print(json.dumps(result, indent=2))
            return 0 if result["verdict"] == "VERIFIED" else 1
        if a.init:
            if not (a.calendar and a.seed is not None and a.approved):
                raise forward.ForwardRefused("--init needs --calendar, --seed and --approved")
            if not a.product:
                raise forward.ForwardRefused("--init needs --product (NQ or MNQ): the owner's data decision")
            path = forward.init_config(OUT, registry_rows=read_registry(), calendar_path=Path(a.calendar),
                                       seed=a.seed, approved=a.approved, product=a.product)
            print(json.dumps({"written": str(path.relative_to(ROOT))}, indent=2))
            return 0
        summary = forward.rebuild(OUT, sessions=forward_sessions(product()), load=load_raw, normalize=_normalize,
                                  kill_path=KILL)
        print(json.dumps({k: summary[k] for k in ("group", "admitted_sessions", "evaluation_sessions", "refused",
                                                  "runs", "evaluation")}, indent=2, default=str))
        return 0
    except forward.ForwardRefused as exc:
        print(json.dumps({"refused": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
