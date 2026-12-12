"""Operational health of the MNQ-C1 forward paper workflow. Read-only checks; the caller decides what to do.

Fail-closed rule for unattended runs: any FAIL means the daily run must not start (the previous journals stay as they
are), and an alert is raised. WARN means run, but tell the owner. Checks:
- disk: free space on the volume holding the evidence (a rebuild writes a staging copy of every journal);
- collector: its last state, how many scheduled sessions it is behind, and the catch-up stall risk (weekdays that can
  never be admitted, such as holidays and early closes, stay pending and eat the collector's 10-session catch-up limit);
- data latency: measured from the collector's own receipts (same-day fetches show the provider's delay);
- protocol: the pinned sources and runtime still match the frozen FORWARD_CONFIG.json;
- kill switch; journals' hash chains; processing lag; backup age against the newest evidence.
Nothing here reads a provider key or prints a status file's error text.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from src.paper_execution import forward_versions

ROOT = Path(__file__).resolve().parents[2]
ET = ZoneInfo("America/New_York")
FORWARD = forward_versions.folder()     # the active protocol (v2 supersedes v1, which was never evaluated)
EVIDENCE = ROOT / "data/futures/prospective/evidence.jsonl"
STATE = ROOT / "data/futures/prospective/state.json"
BACKUPS = Path.home() / "ThesisForge_Backups"
KILL = ROOT / "data/paper/KILL"
DISK_FAIL_BYTES = 2 * 1024 ** 3
DISK_WARN_BYTES = 5 * 1024 ** 3
CATCHUP_LIMIT = 10                       # prospective_futures_collector.MAX_CATCHUP_SESSIONS
COLLECTOR_START = date(2026, 10, 24)     # prospective_futures_collector.START
PRODUCTS = ("ES", "NQ")                  # the collector's products, in its catch-up order
MODE = "FORWARD PAPER · DELAYED DATA (end of day): not real-time paper trading"
# A FAIL in one of these stops the daily run before it reads or writes anything (fail closed). Others alert only.
BLOCKING = {"disk", "protocol", "collector_state", "health_error"}
AGENTS = ("com.thesisforge.prospective-futures", "com.arca.paper-c1-forward")


def _item(name: str, level: str, detail: str, **data) -> dict:
    return {"check": name, "level": level, "detail": detail, **data}


def disk(path: Path = ROOT, usage=shutil.disk_usage) -> dict:
    free = usage(path).free
    level = "FAIL" if free < DISK_FAIL_BYTES else "WARN" if free < DISK_WARN_BYTES else "OK"
    return _item("disk", level, f"{free / 1024 ** 3:.1f} GB free (fail below 2 GB, warn below 5 GB)", free_bytes=free)


def latency(rows: list[dict]) -> dict:
    """Provider delay from same-day fetches: the newest bar returned versus the time of the fetch."""
    lags = []
    for r in rows:
        if r.get("event_type") != "session_rejection":
            continue
        for rec in r.get("source_receipts", []):
            if rec.get("ticker") == r.get("selected_contract") and rec.get("last_window_start_utc"):
                got, last = datetime.fromisoformat(rec["retrieved_at"]), datetime.fromisoformat(rec["last_window_start_utc"])
                lags.append((got - last - timedelta(minutes=1)).total_seconds() / 3600)
    if not lags:
        return _item("data_latency", "WARN", "no same-day fetch on file to measure the delay", hours=None)
    lags.sort()
    median = lags[len(lags) // 2]
    return _item("data_latency", "OK", f"provider delay {median:.1f} h (median of {len(lags)} same-day fetches): "
                 "end-of-day delayed-data simulation only; real-time paper trading is not possible on this feed",
                 hours=round(median, 2), samples=len(lags), realtime=median < 0.05)


def collector(rows: list[dict], calendar: dict, product: str, today: date, state: dict | None,
              now: datetime | None = None) -> list[dict]:
    scheduled, early = calendar["scheduled_sessions"], set(calendar.get("early_close", {}))
    accepted = {(r.get("product"), r.get("session")) for r in rows if r.get("event_type") == "session"}
    admitted = sorted(s for p, s in accepted if p == product)
    latest = admitted[-1] if admitted else None
    past = [d for d in scheduled if d < today.isoformat()]
    expected = past[-1] if past else None
    behind = [d for d in past if latest and d > latest and d not in early]
    # One session behind is the normal state for part of each day: the provider completes a session about 8 h after
    # its close, and the collector admits it on its next run. Early closes are never admitted (390-minute rule).
    level = "OK" if len(behind) <= 1 else "WARN" if len(behind) == 2 else "FAIL"
    out = [_item("freshness", level, f"latest admitted {latest}, expected {expected}; {len(behind)} scheduled session(s) "
                 "behind" + (" (normal: the provider delay plus the collector's next run)" if len(behind) == 1 else ""),
                 behind=behind, latest=latest, expected=expected)]
    # The collector retries, oldest first, every (ES|NQ, weekday) since its start that is not yet accepted, at most
    # 2 x 10 pairs a run. Catch-up policy catchup_calendar_v1 (prospective_futures_collector, owner approved 2026-11-18):
    # weekdays inside the bound calendar that are not scheduled (closures) are skipped, and an early close stops being
    # retried once a missing-RTH-minutes rejection was recorded after the provider completed it (session + 1 day 12:00
    # UTC). Anything else not accepted (an outage, a weekday beyond the calendar) still holds a pair.
    sched = set(scheduled)
    lo, hi = (scheduled[0], scheduled[-1]) if scheduled else (None, None)
    closure = lambda w: bool(lo) and lo <= w <= hi and w not in sched
    settled = set()
    for r in rows:
        s = str(r.get("session"))
        if r.get("event_type") == "session_rejection" and s in early and any("missing_rth_minutes" in str(i) for i in r.get("issues") or []):
            try:
                rec = datetime.fromisoformat(str(r.get("recorded_at")))
            except ValueError:
                continue
            if rec.tzinfo and rec >= datetime.combine(date.fromisoformat(s), datetime.min.time(), tzinfo=timezone.utc) + timedelta(days=1, hours=12):
                settled.add((str(r.get("product")), s))
    weekdays, d = [], COLLECTOR_START
    while d <= date(int(scheduled[-1][:4]), 12, 31) if scheduled else d < today:
        if d.weekday() < 5:
            weekdays.append(d.isoformat())
        d += timedelta(days=1)
    newest = max((s for _, s in accepted), default=None)
    stuck = [(p, w) for w in weekdays if newest and w < newest and not closure(w) for p in PRODUCTS
             if (p, w) not in accepted and (p, w) not in settled]
    free = CATCHUP_LIMIT * 2 - len(stuck)
    # ahead: inside the bound calendar every closure is skipped and every early close settles after one completed rejection,
    # so no known weekday holds a pair permanently. Beyond the calendar's end the closures are unknown (calendar_coverage).
    future = []
    def reached(free_left: int):                                 # the future weekday at which only free_left pairs remain
        k = (free - free_left + 1) // 2                          # each such weekday takes both products' pairs
        return None if k > len(future) else future[k - 1] if k > 0 else today.isoformat()
    degraded, stall = reached(2), reached(0)
    level = "FAIL" if free < 2 else "WARN" if free <= CATCHUP_LIMIT else "OK"
    out.append(_item("catchup_window", level,
                     (f"{len(stuck)} of the collector's {CATCHUP_LIMIT * 2} catch-up pairs are held by weekdays it has not "
                      f"accepted (outages); closures are skipped and early closes settle (catchup_calendar_v1). No stall "
                      f"is projected within the bound calendar (ends {hi}); beyond it closures are unknown")
                     if degraded is None else
                     (f"{len(stuck)} of the collector's {CATCHUP_LIMIT * 2} catch-up pairs are held by unaccepted weekdays; "
                      f"from {degraded} it can fetch only one session a run and from {stall} nothing new"),
                     stuck=[f"{p}:{w}" for p, w in stuck], free_pairs=free, one_session_a_run_from=degraded,
                     stalls_from=stall, never_admittable_ahead=future))
    if state:
        status, started = state.get("status"), state.get("started_at")
        age_h = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(started)).total_seconds() / 3600 \
            if status == "RUNNING" and started else None
        if age_h is not None and age_h < 3:
            level, detail = "FAIL", f"collector running now (started {age_h:.1f} h ago): defer, one heavy process at a time"
        elif status in ("FAILED", "RUNNING", "UNREADABLE"):
            level, detail = "WARN", f"last run {status}" + (" and never finished: the next run recovers it" if age_h else "")
        else:
            level, detail = "OK", f"last run {status}, target {state.get('target_session')}"
        out.append(_item("collector_state", level, detail, **state))
    else:
        out.append(_item("collector_state", "WARN", "no collector state file"))
    return out


def stage(rows: list[dict], config: dict, warmup: int = 20) -> dict:
    """Whether the daily run can have anything to evaluate yet, from the collector's ledger alone: the first `warmup`
    admitted sessions are warm-up, and only sessions collected after the registration boundary are evaluated."""
    if not config:
        return _item("forward_stage", "OK", "no forward protocol", waiting_for_evaluation=True, admitted=0, evaluable=[])
    boundary = datetime.fromisoformat(config["evaluation_boundary"])
    mine = [r for r in rows if r.get("event_type") == "session" and r.get("product") == config.get("product")]
    admitted = sorted({r["session"] for r in mine})
    after = {r["session"] for r in mine if datetime.fromisoformat(r["recorded_at"]) > boundary
             and r["session"] > boundary.astimezone(ET).date().isoformat()}
    evaluable = [d for d in admitted[warmup:] if d in after]
    detail = (f"warm-up {min(len(admitted), warmup)} of {warmup}; {len(evaluable)} evaluation session(s) admitted"
              + ("" if evaluable else ": the daily run is expected to refuse with nothing to evaluate"))
    return _item("forward_stage", "OK", detail, waiting_for_evaluation=not evaluable, admitted=len(admitted),
                 evaluable=evaluable)


def calendar_coverage(calendar: dict, config: dict, today: date, first_evaluation: str | None = None) -> dict:
    """forward_stats ends the evaluation (DURATION_EXHAUSTED) at the first evaluation session 24 calendar months after
    the first one, but the daily run refuses any admitted session outside the bound calendar. So the calendar must hold
    a session in that month. Until the first evaluation session is known, the boundary's month stands in for it."""
    days = calendar["scheduled_sessions"]
    if not days or not config:
        return _item("calendar_coverage", "WARN", "no bound calendar")
    start = (date.fromisoformat(first_evaluation) if first_evaluation
             else datetime.fromisoformat(config["evaluation_boundary"]).astimezone(ET).date())
    m = start.year * 12 + start.month - 1 + 24
    month = f"{m // 12:04d}-{m % 12 + 1:02d}"
    covered = any(d[:7] == month for d in days)
    left = len([d for d in days if d >= today.isoformat()])
    level = "OK" if covered else "FAIL" if left <= 20 else "WARN"
    basis = f"the first evaluation session, {first_evaluation}" if first_evaluation else "the boundary (no evaluation session yet)"
    detail = (f"bound calendar ends {days[-1]} ({left} scheduled sessions left); the 24-month limit falls in {month}, "
              f"counted from {basis}" + ("" if covered else f". After {days[-1]} every daily run refuses before that "
                                         "limit, and extending the calendar needs a versioned protocol amendment"))
    return _item("calendar_coverage", level, detail, calendar_ends=days[-1], sessions_left=left, verdict_month=month,
                 counted_from=first_evaluation or "boundary")


def agents(run=subprocess.run) -> list[dict]:
    out = []
    for label in AGENTS:
        try:
            res = run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True, timeout=10)
        except Exception as exc:                                 # launchctl unavailable (e.g. inside a sandbox)
            out.append(_item(f"agent:{label}", "WARN", f"could not query launchd: {type(exc).__name__}"))
            continue
        if res.returncode != 0:
            level = "WARN" if label == "com.arca.paper-c1-forward" else "FAIL"
            out.append(_item(f"agent:{label}", level, "not loaded" + (" (installing it is the owner's decision)"
                                                                       if label == "com.arca.paper-c1-forward" else "")))
            continue
        text = res.stdout
        last = next((ln.split("=")[1].strip() for ln in text.splitlines() if "last exit code" in ln), "never")
        out.append(_item(f"agent:{label}", "OK", f"loaded; last exit code {last}"
                         + (" (expected: the collector exits non-zero whenever a session in its run was rejected, and the 18:30 run"
                               " always fetches that day's session before the provider completes it; freshness and"
                               " the collector state above are the real signals)"
                            if label == "com.thesisforge.prospective-futures" and last == "1" else "")))
    return out


def protocol() -> list[dict]:
    from src.paper_execution import forward
    config = FORWARD / "FORWARD_CONFIG.json"
    if not config.exists():
        return [_item("protocol", "FAIL", "no FORWARD_CONFIG.json")]
    try:
        issues = forward._check(json.loads(config.read_text()), forward.load_calendar(FORWARD / "CALENDAR.json"))
    except Exception as exc:
        return [_item("protocol", "FAIL", f"cannot check the protocol: {exc}")]
    group = json.loads(config.read_text()).get("group", "?")
    return [_item("protocol", "FAIL" if issues else "OK",
                  f"{group}: " + ("; ".join(issues) or "pinned sources and runtime match"), group=group)]


def journals() -> list[dict]:
    from src.paper_execution.journal import Journal
    out = []
    for run in ("c1_s1", "c1_s3", "control_s1"):
        path = FORWARD / run / "journal.jsonl"
        if not path.exists():
            out.append(_item(f"journal:{run}", "OK", "not created yet (no evaluation session processed)"))
            continue
        try:
            rows = Journal(path).rows()
            out.append(_item(f"journal:{run}", "OK", f"{len(rows)} rows, chain verified"))
        except Exception as exc:
            out.append(_item(f"journal:{run}", "FAIL", f"{type(exc).__name__}: {exc}"))
    return out


def session_review(folder: Path | None = None) -> dict:
    """The per-session audit (scripts/paper/review_c1_sessions.py) must cover the latest processed run and pass.
    Advisory: a failed review alerts but does not stop the next run, so collection of evidence continues."""
    folder = folder or FORWARD
    if not any((folder / run / "journal.jsonl").exists() for run in ("c1_s1", "c1_s3", "control_s1")):
        return _item("session_review", "OK", "nothing to review: no journal yet")
    path, log = folder / "SESSION_REVIEW.json", folder / "PROCESSING_LOG.jsonl"
    if not path.exists():
        return _item("session_review", "WARN", "journals exist but no session review has been written")
    review = json.loads(path.read_text())
    last = json.loads(log.read_text().splitlines()[-1]).get("processed_at") if log.exists() else None
    if not review.get("ok"):
        failed = sorted({f"{run}:{c['check']}" for run, r in review["runs"].items() for c in r["checks"] if not c["ok"]})
        return _item("session_review", "FAIL", f"session review FAILED: {', '.join(failed)}", reviewed_at=review["reviewed_at"])
    if review.get("last_processed") != last:
        return _item("session_review", "WARN", f"the review ({review.get('last_processed')}) predates the latest run ({last})")
    return _item("session_review", "OK", f"all checks passed through {review.get('latest_session')} "
                 f"({len(review.get('expected_evaluation_sessions', []))} evaluation sessions)", reviewed_at=review["reviewed_at"])


def backup(backups: Path | None = None) -> dict:
    backups = backups or BACKUPS
    evidence = [p for p in (FORWARD.glob("**/*") if FORWARD.exists() else []) if p.is_file()]
    newest = max((p.stat().st_mtime for p in evidence), default=0.0)
    try:
        folders = sorted(p for p in backups.iterdir() if p.is_dir() and p.name[:1] == "2")
    except OSError:
        return _item("backup", "WARN", f"cannot read {backups}")
    if not folders:
        return _item("backup", "WARN", "no backup found")
    last = folders[-1]
    stamp = datetime.strptime(last.name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
    level = "OK" if stamp >= newest else "WARN"
    return _item("backup", level, f"latest backup {last.name}" + ("" if level == "OK" else ": forward evidence changed since"))


def _safe(name: str, fn):
    """A check that cannot run is a FAIL that blocks the run: the health gate fails closed."""
    try:
        out = fn()
        return out if isinstance(out, list) else [out]
    except Exception as exc:                                     # noqa: BLE001 - report, never raise from the gate
        return [_item("health_error", "FAIL", f"{name} could not be checked: {type(exc).__name__}: {exc}")]


def check(*, today: date | None = None, now: datetime | None = None, include_agents: bool = True) -> dict:
    from src.paper_execution import forward
    now = now or datetime.now(timezone.utc)
    today = today or now.astimezone(ET).date()
    rows = [json.loads(line) for line in EVIDENCE.read_text().splitlines()] if EVIDENCE.exists() else []
    config_path, calendar_path = FORWARD / "FORWARD_CONFIG.json", FORWARD / "CALENDAR.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    calendar = forward.load_calendar(calendar_path) if calendar_path.exists() else {"scheduled_sessions": [], "early_close": {}}
    state = json.loads(STATE.read_text()) if STATE.exists() else None
    if state:                                                    # named fields only: never the error text
        state = {k: state.get(k) for k in ("status", "target_session", "completed_at", "failed_at", "started_at")}
    items = _safe("disk", disk) + _safe("data latency", lambda: latency(rows))
    items += _safe("collector", lambda: collector(rows, calendar, config.get("product", "NQ"), today, state, now))
    items += _safe("protocol", protocol)
    items += _safe("calendar coverage", lambda: calendar_coverage(
        calendar, config, today, (stage(rows, config)["evaluable"] or [None])[0]))
    items += _safe("forward stage", lambda: stage(rows, config))
    items.append(_item("kill_switch", "WARN" if KILL.exists() else "OK", "ON: runs refuse" if KILL.exists() else "off"))
    items += _safe("journals", journals)
    items += _safe("session review", session_review)
    log_path = FORWARD / "PROCESSING_LOG.jsonl"
    log = log_path.read_text().splitlines() if log_path.exists() else []
    items.append(_item("last_run", "OK", f"last processed {json.loads(log[-1]).get('processed_at')}" if log
                       else "never: nothing to evaluate until the warm-up ends"))
    items += _safe("backup", backup)
    if include_agents:
        items += _safe("agents", agents)
    for i in items:
        i["blocks_run"] = i["check"] in BLOCKING or i["check"].startswith("journal:")
    levels = [i["level"] for i in items]
    overall = "FAIL" if "FAIL" in levels else "WARN" if "WARN" in levels else "OK"
    blocked = [i["check"] for i in items if i["blocks_run"] and i["level"] == "FAIL"]
    waiting = next((i["waiting_for_evaluation"] for i in items if i["check"] == "forward_stage"), False)
    return {"schema": "arca_paper_health_v1", "overall": overall, "run_allowed": not blocked, "blocked_by": blocked,
            "waiting_for_evaluation": waiting, "checked_at": now.isoformat(timespec="seconds"), "mode": MODE, "items": items}
