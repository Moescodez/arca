"""Forward paper for MNQ-C1: the six proposed trials, end of day, rebuilt deterministically each day.

Trials (docs/research/FORWARD_PAPER_CANDIDATES.md), each a registry registration made before the warm-up ends:

| Trial                          | Run          | Reward | Slippage | Strategy                    |
|--------------------------------|--------------|--------|----------|-----------------------------|
| TF-PAPER-MNQ-C1-R2-S1 (primary)| `c1_s1`      | 2R     | 1 tick   | C1, frozen decision rules   |
| TF-PAPER-MNQ-C1-R3_2-S1        | `c1_s1`      | 1.5R   | 1 tick   | same signals, own account   |
| TF-PAPER-MNQ-C1-R5_2-S1        | `c1_s1`      | 2.5R   | 1 tick   |                             |
| TF-PAPER-MNQ-C1-R3-S1          | `c1_s1`      | 3R     | 1 tick   |                             |
| TF-PAPER-MNQ-C1-R2-S3          | `c1_s3`      | 2R     | 3 ticks  | cost stress                 |
| TF-PAPER-MNQ-C1-RANDOM-R2-S1   | `control_s1` | 2R     | 1 tick   | seeded random control       |

Protocol, fixed in FORWARD_CONFIG.json when the trials are registered (`init_config`) and checked on every run:
- **Boundary:** the latest registration time of the six. Sessions collected at or before it are never evaluated.
- **Warm-up:** the first 20 admitted sessions, whenever collected, feed indicators and prior-session levels only;
  any signal in them is journalled `WARMUP_NOT_TRADED`. Both the strategy and the runner enforce it.
- **Execution:** `replay_resting_limit_v2` (limit eligible for one 5-minute bar, same-bar re-entry blocked) with
  C1's frozen decision rules (`c1_policy`). Research profile, $1.22 a round turn, MNQ economics on NQ bars.
- **Calendar:** C1's prior session is the previous *scheduled* session, so a dated exchange schedule is bound by
  hash; every admitted session must be in it.
- **Determinism and recovery:** each run rebuilds every journal from scratch into a staging file. The existing
  journal must be a byte prefix of the rebuild (else refused: nondeterminism, changed code or runtime, revised data
  or tampering), and only then is it atomically replaced. A crash at any point leaves the previous journal intact;
  rerunning redoes the work. The global kill file stops processing before anything is written.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from fractions import Fraction
from pathlib import Path

import shutil
import tempfile
from datetime import date

from datetime import time, timezone
from zoneinfo import ZoneInfo

from src.paper_execution import account_sim, environment, forward_report, forward_stats
from src.paper_execution import topstep_rules as tr
from src.paper_execution.journal import Journal
from src.paper_execution.c1_policy import C1DecisionPolicy, C1Rules
from src.paper_execution.c1_random_control import SPEC as CONTROL_SPEC, C1RandomControl
from src.paper_execution.c1_strategy import C1Strategy
from src.paper_execution.report import build
from src.paper_execution.runner import ForwardFeed, PaperRun, reward_label

WARMUP_SESSIONS = 20
GROUP = "TF-PAPER-MNQ-C1-v1"
TRIALS = {
    "TF-PAPER-MNQ-C1-R2-S1": ("c1_s1", Fraction(2)),
    "TF-PAPER-MNQ-C1-R3_2-S1": ("c1_s1", Fraction(3, 2)),
    "TF-PAPER-MNQ-C1-R5_2-S1": ("c1_s1", Fraction(5, 2)),
    "TF-PAPER-MNQ-C1-R3-S1": ("c1_s1", Fraction(3)),
    "TF-PAPER-MNQ-C1-R2-S3": ("c1_s3", Fraction(2)),
    "TF-PAPER-MNQ-C1-RANDOM-R2-S1": ("control_s1", Fraction(2)),
}
RUNS = {"c1_s1": {"strategy": "C1", "slip": 1}, "c1_s3": {"strategy": "C1", "slip": 3},
        "control_s1": {"strategy": "CONTROL", "slip": 1}}
SOURCES = ("src/paper_execution/c1_strategy.py", "src/paper_execution/c1_policy.py",
           "src/paper_execution/c1_random_control.py", "src/paper_execution/runner.py",
           "src/paper_execution/controller.py", "src/paper_execution/fake_adapter.py", "src/paper_execution/ledger.py",
           "src/paper_execution/profiles.py", "src/paper_execution/forward.py", "src/paper_execution/forward_stats.py",
           "src/paper_execution/report.py", "src/paper_execution/journal.py", "src/paper_execution/forward_report.py",
           "src/paper_execution/account_sim.py")
BACKFILL_HOURS = 96                 # collected more than 4 days after the close: flagged as backfilled (still forward)
ACCOUNT_RULES = "configs/tradeify/select_rules_2026-11-10.json"
PRODUCTS = {"NQ": "NQ bars with MNQ economics (a substitution: C1 was developed on native MNQ bars)",
            "MNQ": "native MNQ bars, as the frozen development study"}
PRIMARY, STRESS, CONTROL = "TF-PAPER-MNQ-C1-R2-S1", "TF-PAPER-MNQ-C1-R2-S3", "TF-PAPER-MNQ-C1-RANDOM-R2-S1"
ROOT = Path(__file__).resolve().parents[2]


class ForwardRefused(RuntimeError):
    """Nothing was written. The message says why."""


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_calendar(path: Path) -> dict:
    """A dated exchange schedule: {"source", "scheduled_sessions": [...], "early_close": {date: "HH:MM" CT}}."""
    raw = json.loads(Path(path).read_text())
    days = raw.get("scheduled_sessions")
    if not raw.get("source") or not isinstance(days, list) or days != sorted(set(days)) or not days:
        raise ForwardRefused("calendar needs a source and sorted, unique scheduled_sessions")
    return {"sha256": sha(path), "source": raw["source"], "scheduled_sessions": days,
            "early_close": raw.get("early_close", {})}


def init_config(out_dir: Path, *, registry_rows: list[dict], calendar_path: Path, seed: int, approved: str,
                product: str = "NQ", group: str = GROUP, mode: str = "FORWARD_EOD") -> Path:
    """`mode="SYNTHETIC"` with another `group` is the launch rehearsal: same code path, labelled synthetic."""
    """Write FORWARD_CONFIG.json once, after all six trials are registered. Refuses to overwrite."""
    out_dir = Path(out_dir)
    path = out_dir / "FORWARD_CONFIG.json"
    if path.exists():
        raise ForwardRefused(f"{path} exists: a forward protocol is written once")
    regs = {r["strategy_id"]: r for r in registry_rows if r.get("event_type") == "experiment_registration"
            and r.get("strategy_id") in TRIALS}
    missing = sorted(set(TRIALS) - set(regs))
    if missing:
        raise ForwardRefused(f"not registered: {missing}")
    if type(seed) is not int or not approved:
        raise ForwardRefused("an integer control seed and the owner's approval text are required")
    if product not in PRODUCTS:
        raise ForwardRefused(f"feed product must be one of {sorted(PRODUCTS)}")
    calendar = load_calendar(calendar_path)                # bound by copy: the protocol folder is self-contained
    boundary = max(datetime.fromisoformat(r["recorded_at"]) for r in regs.values())
    if boundary.tzinfo is None:
        raise ForwardRefused("registration times must be timezone-aware")
    if mode not in ("FORWARD_EOD", "SYNTHETIC") or (mode == "SYNTHETIC") == (group == GROUP):
        raise ForwardRefused("a rehearsal is SYNTHETIC under its own group; only FORWARD_EOD uses the registered group")
    config = {"group": group, "mode": mode, "trials": {t: {"run": run, "reward": str(rw),
                                              "registered_at": regs[t]["recorded_at"]} for t, (run, rw) in TRIALS.items()},
              "evaluation_boundary": boundary.isoformat(), "warmup_sessions": WARMUP_SESSIONS,
              "product": product, "product_note": PRODUCTS[product], "symbol": "MNQ",
              "execution": "replay_resting_limit_v2", "control_seed": seed,
              "control_spec": CONTROL_SPEC, "calendar": {"file": "CALENDAR.json", "sha256": calendar["sha256"],
                                                         "source": calendar["source"]},
              "rules": C1Rules(same_bar_reentry_block=True).describe(), "approved": approved,
              "runtime": environment.runtime(), "sources": {p: sha(ROOT / p) for p in SOURCES}}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "CALENDAR.json").write_bytes(Path(calendar_path).read_bytes())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return path


def _check(config: dict, calendar: dict) -> list[str]:
    issues = []
    if calendar["sha256"] != config["calendar"]["sha256"]:
        issues.append("calendar file changed since the protocol was written")
    issues += [f"runtime {p}" for p in environment.problems(strict=False)]
    now = environment.runtime()
    issues += [f"runtime {k}: protocol {v}, running {now[k]}" for k, v in config["runtime"].items() if now.get(k) != v]
    issues += [f"source changed: {p}" for p, h in config["sources"].items() if sha(ROOT / p) != h]
    return issues


def _strategy(kind: str, scheduled: list[str], evaluation: list[str], seed: int):
    if kind == "C1":
        return C1Strategy(scheduled, evaluation_sessions=evaluation)
    return C1RandomControl(scheduled, seed=seed, evaluation_sessions=evaluation)


def evaluation_plan(feed: ForwardFeed, days: list[str]) -> list[str]:
    forward = set(feed.evaluation_sessions)
    return [d for d in days[WARMUP_SESSIONS:] if d in forward]


def rebuild(out_dir: Path, *, sessions: list[dict], load, normalize, kill_path: Path) -> dict:
    """Rebuild every run's journal from the admitted sessions, verify it extends the last one, then replace it."""
    out_dir = Path(out_dir)
    if Path(kill_path).exists():
        raise ForwardRefused(f"global kill present ({kill_path}): forward processing is stopped")
    config_path = out_dir / "FORWARD_CONFIG.json"
    if not config_path.exists():
        raise ForwardRefused("no FORWARD_CONFIG.json: register the six trials and run init first")
    config = json.loads(config_path.read_text())
    calendar = load_calendar(out_dir / config["calendar"]["file"])
    issues = _check(config, calendar)
    if issues:
        raise ForwardRefused("; ".join(issues))
    rows = [r for r in sessions if r.get("product") == config["product"]]
    seen = [r["session"] for r in rows]
    if len(seen) != len(set(seen)):
        raise ForwardRefused(f"duplicate session rows: {sorted({d for d in seen if seen.count(d) > 1})}")
    boundary = datetime.fromisoformat(config["evaluation_boundary"])
    feed = ForwardFeed(config["product"], boundary, rows, load, normalize)
    try:
        data = feed.data(include_warmup=True)
    except ValueError as exc:
        raise ForwardRefused(str(exc)) from exc
    days = sorted(set(data.session))
    outside = sorted(set(days) - set(calendar["scheduled_sessions"]))
    if outside:
        raise ForwardRefused(f"admitted sessions missing from the bound calendar: {outside}")
    evaluation = evaluation_plan(feed, days)
    if not evaluation:
        raise ForwardRefused(f"{len(days)} admitted sessions, {WARMUP_SESSIONS} are warm-up and only sessions "
                             f"collected after {boundary.isoformat()} are evaluated: nothing to evaluate yet")
    cal = tr.Calendar(calendar["source"], early_close={datetime.fromisoformat(d).date(): datetime.strptime(t, "%H:%M").time()
                                                        for d, t in calendar["early_close"].items()})
    summary = {"group": config["group"], "admitted_sessions": len(days), "warmup": days[:WARMUP_SESSIONS],
               "evaluation_sessions": evaluation, "refused": feed.refused, "runs": {}}
    reports = {}
    meta = {}
    for row in feed.warmup + feed.sessions:                  # honest provenance: when each session was collected
        closed = datetime.combine(date.fromisoformat(row["session"]), time(16), tzinfo=ZoneInfo("America/New_York"))
        lag = int((datetime.fromisoformat(row["recorded_at"]) - closed).total_seconds() // 3600)
        meta[row["session"]] = {"recorded_at": row["recorded_at"], "collection_lag_hours": lag,
                                "backfilled": lag > BACKFILL_HOURS}
    for run_name, spec in RUNS.items():
        rewards = sorted(rw for (r, rw) in TRIALS.values() if r == run_name)
        folder = out_dir / run_name
        folder.mkdir(parents=True, exist_ok=True)
        final, staging = folder / "journal.jsonl", folder / "journal.rebuild.jsonl"
        if staging.exists():                            # an interrupted rebuild: kept for inspection, never reused
            n = len(list(folder.glob("journal.rebuild.*.interrupted")))
            os.replace(staging, folder / f"journal.rebuild.{n + 1}.interrupted")
        policy = C1DecisionPolicy(tick=0.25, point_value=2.0, fee=1.22, rules=C1Rules(**config["rules"]))
        run = PaperRun(run_id=f"{config['group']}:{run_name}", mode=config.get("mode", "FORWARD_EOD"),
                       strategy=_strategy(spec["strategy"], calendar["scheduled_sessions"], evaluation,
                                          config["control_seed"]),
                       strategy_config={"strategy": spec["strategy"], "trials": sorted(
                           t for t, (r, _) in TRIALS.items() if r == run_name), "sources": config["sources"],
                           "control_seed": config["control_seed"] if spec["strategy"] == "CONTROL" else None},
                       symbol=config["symbol"], journal_path=staging, calendar=cal, kill_path=kill_path,
                       registration=config["group"], rewards=rewards, slip_ticks=spec["slip"], entry_eligible_bars=5,
                       flat_et_minute=955, evaluation_sessions=evaluation, policy=policy, entry_kind="LIMIT",
                       evaluation_rule={"warmup_sessions": WARMUP_SESSIONS, "boundary": config["evaluation_boundary"]},
                       session_meta={d: m for d, m in meta.items() if d in days},
                       feed={"kind": "prospective_collector", "product": config["product"],
                             "protocol_sha256": sha(config_path), "calendar_sha256": calendar["sha256"],
                             "runtime": config["runtime"]})
        run.run(data)
        new = staging.read_bytes()
        if final.exists():
            old = final.read_bytes()
            if not new.startswith(old):
                os.replace(staging, folder / "journal.rebuild.diverged")
                raise ForwardRefused(f"{run_name}: the rebuild does not extend the existing journal; refused "
                                     "(changed code, runtime or data, or tampering). Kept as journal.rebuild.diverged")
        fd = os.open(staging, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(staging, final)
        dir_fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        report = build(final)
        tmp = folder / "report.json.tmp"
        tmp.write_text(json.dumps(report, indent=2, default=str) + "\n")
        os.replace(tmp, folder / "report.json")
        summary["runs"][run_name] = {"journal_sha256": sha(final), "report_sha256": report["report_sha256"],
                                     "arms": {reward_label(rw): report["arms"][f"{run.run_id}:{reward_label(rw)}"]["stats"]
                                              for rw in rewards}}
        reports[run_name] = (run.run_id, report)
    evaluation = evaluate(config, reports, evaluation)
    tmp = out_dir / "evaluation.json.tmp"
    tmp.write_text(json.dumps(evaluation, indent=2, default=str) + "\n")
    os.replace(tmp, out_dir / "evaluation.json")
    summary["evaluation"] = {k: evaluation[k] for k in ("verdict", "label", "primary_trades", "evaluation_sessions")}
    account_view = accounts(reports, data, evaluation=summary["evaluation_sessions"],
                            journal=out_dir / "c1_s1" / "journal.jsonl")
    daily = forward_report.build_daily(group=config["group"], trials=TRIALS, runs=RUNS, reports=reports,
                                       evaluation=evaluation, account_view=account_view, summary=summary,
                                       session_meta={d: m for d, m in meta.items() if d in days})
    for name, text in (("DAILY_REPORT.json", json.dumps(daily, indent=2, default=str) + "\n"),
                       ("DAILY_REPORT.md", forward_report.render(daily))):
        tmp = out_dir / (name + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, out_dir / name)
    with open(out_dir / "PROCESSING_LOG.jsonl", "a") as log:  # wall time lives here, never in the journals
        log.write(json.dumps({"processed_at": datetime.now(timezone.utc).isoformat(), "runtime": environment.runtime(),
                              "admitted_sessions": len(days), "evaluation_sessions": len(evaluation),
                              "latest_session": days[-1], "verdict": evaluation["verdict"],
                              "journals": {r: summary["runs"][r]["journal_sha256"] for r in summary["runs"]},
                              "refused": feed.refused}) + "\n")
    return summary


def accounts(reports: dict, data, *, evaluation: list[str], journal: Path) -> dict:
    """Tradeify Select rules on the primary arm's forward trades (observed path; secondary to the strategy verdict)."""
    rules_path = ROOT / ACCOUNT_RULES
    rules = account_sim.load_rules(rules_path)
    run_id, report = reports["c1_s1"]
    arm = f"{run_id}:{reward_label(TRIALS[PRIMARY][1])}"
    bars = {}
    for i in range(data.n):
        m = data.bar(i)
        bars[m.start_utc * 1000] = (round(m.high / 0.25), round(m.low / 0.25))
    rows = [json.loads(line)["event"] for line in journal.read_text().splitlines()]   # signal volumes
    units = account_sim.units_from_journal(report, rows, arm, bars)
    out = {"rules": {"file": ACCOUNT_RULES, "sha256": sha(rules_path), "retrieved": rules["retrieved"]},
           "label": "SIMULATION of account rules on forward paper trades; secondary to the strategy verdict",
           "observed_path": {}}
    for mode in ("fixed", "scaled"):
        for size in ("50K", "100K", "300K"):
            for policy in ("FLEX", "DAILY"):
                out["observed_path"][f"{mode}:{size}:{policy}"] = account_sim.lifecycle(
                    evaluation, units, rules, size_label=size, policy=policy, mode=mode)
    return out


def evaluate(config: dict, reports: dict, evaluation_sessions: list[str]) -> dict:
    """The pre-registered evaluation (forward_stats) over the three runs' reports. Deterministic: no wall clock."""
    def rows(trial: str) -> list[dict]:
        run_name, reward = TRIALS[trial]
        run_id, report = reports[run_name]
        arm = f"{run_id}:{reward_label(reward)}"
        return forward_stats.trade_rows(report, arm, RUNS[run_name]["slip"], 50, evaluation_sessions)

    run_id, primary_report = reports["c1_s1"]
    secondaries = {t.split("-C1-")[1]: rows(t) for t in TRIALS if t not in (PRIMARY, STRESS, CONTROL)}
    result = forward_stats.evaluate(
        primary=rows(PRIMARY), control=rows(CONTROL), stress=rows(STRESS), secondaries=secondaries,
        sessions=evaluation_sessions, first_session=evaluation_sessions[0] if evaluation_sessions else None,
        primary_halted=primary_report["arms"][f"{run_id}:{reward_label(TRIALS[PRIMARY][1])}"]["halted"],
        today=date.fromisoformat(evaluation_sessions[-1]) if evaluation_sessions else date.min)
    category = "registered forward evaluation" if config.get("mode", "FORWARD_EOD") == "FORWARD_EOD" else "synthetic rehearsal"
    return {"group": config["group"], "category": category, **result}


def verify(out_dir: Path, *, sessions: list[dict], load, normalize) -> dict:
    """Independent check of a forward folder: every journal's hash chain, then a from-scratch rebuild in a separate
    directory from the same protocol, calendar and data, which must reproduce every journal and report byte for byte."""
    out_dir = Path(out_dir)
    result = {"chains": {}, "rebuild_identical": {}, "reports_identical": {}}
    for run_name in RUNS:
        final = out_dir / run_name / "journal.jsonl"
        if not final.exists():
            result["chains"][run_name] = "MISSING"
            continue
        try:
            Journal(final).rows()                           # every checksum link and ledger transition re-checked
            result["chains"][run_name] = "OK"
        except Exception as exc:                            # corrupt or torn: reported, never repaired here
            result["chains"][run_name] = f"CORRUPT: {type(exc).__name__}: {exc}"
    with tempfile.TemporaryDirectory(prefix="c1_forward_verify_") as tmp:
        copy = Path(tmp) / "fwd"
        copy.mkdir()
        for name in ("FORWARD_CONFIG.json", "CALENDAR.json"):
            shutil.copyfile(out_dir / name, copy / name)
        rebuild(copy, sessions=sessions, load=load, normalize=normalize, kill_path=Path(tmp) / "no-kill")
        for run_name in RUNS:
            a, b = out_dir / run_name / "journal.jsonl", copy / run_name / "journal.jsonl"
            result["rebuild_identical"][run_name] = a.exists() and a.read_bytes() == b.read_bytes()
            ra, rb = out_dir / run_name / "report.json", copy / run_name / "report.json"
            result["reports_identical"][run_name] = ra.exists() and ra.read_bytes() == rb.read_bytes()
        result["evaluation_identical"] = (out_dir / "evaluation.json").read_bytes() == (copy / "evaluation.json").read_bytes()
    result["verdict"] = "VERIFIED" if (all(v == "OK" for v in result["chains"].values())
                                       and all(result["rebuild_identical"].values())
                                       and all(result["reports_identical"].values())
                                       and result["evaluation_identical"]) else "FAILED"
    return result
