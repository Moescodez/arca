"""The auto-paper tracker's ledger and plumbing. The rule itself is src/cyborg/paper_tracker.py; nothing here decides a result.

    data/journal/cyborg_paper_tracker_v1.jsonl   (append-only, hash-chained; one LIST line per session)

A LIST line holds one session's list as the morning run built it: the Top 10 with their levels and earnings group, and
the other uptrend names of the same screen (the benchmark pool), with the store's last session at that moment. The
first line recorded for a session is the one that counts. The tracker scores a list only from the bars of its own
session on, and only when:
- the trial is registered and the spec, the tracker config and the rule module on disk are the registered ones;
- the owner's words for this use are on the registry (data.paper_use_granted("paper_tracker")).
Building a list reads the store as the screen does (bars up to the list's as-of session). Scoring reads bars from the
tracker's first session, 2026-12-07, on: the owner's grant of 2026-12-07 covers exactly that.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Mapping, Optional

from src.cyborg import data, paper_tracker as tracker, rules, screen, universe
from src.desk.journal import _canon, _iso, _locked, _sha

ROOT = rules.ROOT
PATH = ROOT / "data/journal/cyborg_paper_tracker_v1.jsonl"
SPEC = ROOT / "docs/cyborg/SPEC_CYBORG_PAPER_TRACKER_v1.json"
SCHEMA = "cyborg.paper_tracker.v1"
PINNED = ("configs/cyborg_paper_tracker_v1.json", "src/cyborg/paper_tracker.py")
KEEP_DAYS = 9                    # a list's names stay in the collector's always-store set this many days after its session


class TrackerError(RuntimeError):
    """The tracker cannot run as it stands. Nothing was guessed."""


def file_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ the ledger

def read(path: Path = PATH) -> list[dict[str, Any]]:
    """Every line, after checking the schema, the sequence and the hash chain. Raises at the first bad line."""
    path = Path(path)
    if not path.exists():
        return []
    rows, prev = [], "0" * 64
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
        except ValueError:
            raise TrackerError(f"tracker ledger line {n}: not valid JSON")
        if row.get("schema") != SCHEMA or row.get("seq") != n or row.get("prev_hash") != prev:
            raise TrackerError(f"tracker ledger line {n}: schema, sequence or chain broken")
        if _sha(_canon({k: v for k, v in row.items() if k != "hash"})) != row.get("hash"):
            raise TrackerError(f"tracker ledger line {n}: hash mismatch (edited or corrupt)")
        rows.append(row)
        prev = row["hash"]
    return rows


def verify(path: Path = PATH) -> dict[str, Any]:
    try:
        rows = read(path)
    except TrackerError as exc:
        return {"status": "BROKEN", "error": str(exc)}
    return {"status": "VERIFIED", "events": len(rows), "tip": rows[-1]["hash"] if rows else None}


def _append_list(path: Path, payload: dict[str, Any], now: datetime) -> Optional[dict[str, Any]]:
    """Append one LIST line, unless the session already has one (asked under the same lock)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        rows = read(path)
        if any(r["payload"]["for_session"] == payload["for_session"] for r in rows):
            return None
        body = {"schema": SCHEMA, "seq": len(rows) + 1, "recorded_at": _iso(now.isoformat(), "recorded_at"), "event_type": "LIST",
                "payload": payload, "tracker_config_sha256": tracker.sha(), "prev_hash": rows[-1]["hash"] if rows else "0" * 64}
        row = {**body, "hash": _sha(_canon(body))}
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (_canon(row) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
    return row


def lists(rows: list[dict[str, Any]], p: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One list per session (the first recorded), each with whether it is timely and whether the trial judges it."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        pl = r["payload"]
        if r["event_type"] != "LIST" or pl["for_session"] in out:
            continue
        session, recorded = date.fromisoformat(pl["for_session"]), datetime.fromisoformat(r["recorded_at"])
        last = date.fromisoformat(pl["store_last_session"]) if pl.get("store_last_session") else None
        opened = datetime.combine(session, time(9, 30), tzinfo=rules.ET)
        out[pl["for_session"]] = {**pl, "recorded_at": r["recorded_at"], "timely": tracker.timely(session, recorded, last, p),
                                  "in_rule": tracker.in_rule(pl, p),
                                  "generated_before_open": datetime.fromisoformat(pl["list_generated_utc"]) < opened}
    return [out[k] for k in sorted(out)]


# ------------------------------------------------------------------------------------------------ may it run

def registration(rows: Optional[list[dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    found = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == tracker.TRIAL]
    return found[0] if found else None


def ready(cfg: Mapping[str, Any], rows: Optional[list[dict[str, Any]]] = None, *, spec: Optional[Path] = None, root: Path = ROOT) -> tuple[bool, str]:
    """May the tracker record and score? Registered, the registered spec and pinned files on disk, and the owner's grant."""
    spec = SPEC if spec is None else spec
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    reg = registration(rows)
    if reg is None:
        return False, f"{tracker.TRIAL} is not registered"
    if not Path(spec).exists() or file_sha(spec) != reg.get("spec_sha256"):
        return False, "the tracker spec on disk is not the registered one"
    for rel, digest in json.loads(Path(spec).read_text())["pinned"].items():
        if not (root / rel).exists() or file_sha(root / rel) != digest:
            return False, f"{rel} is not the file the registration pinned: a changed tracker rule is a new version and a new trial"
    if not data.paper_use_granted("paper_tracker", cfg, rows):
        return False, f"the owner's words for the paper tracker are not on the registry ({data.PAPER_USE_RECORD})"
    return True, "registered"


# ------------------------------------------------------------------------------------------------ recording a list

def build_list(cfg: Mapping[str, Any], report: Mapping[str, Any], now: datetime, *, root: Path = data.DATA,
               rows: Optional[list[dict[str, Any]]] = None, source: str = "MORNING_RUN") -> dict[str, Any]:
    """The LIST payload for a morning report: its Top 10 as shown, and the other uptrend names of the same screen.
    The screen is run again on the stored bars up to the report's as-of session; the report must be reproduced exactly."""
    as_of = date.fromisoformat(report["as_of_session"])
    stored = data.stored_sessions(root)
    days = [d for d in stored if d <= as_of][-int(cfg["screen"]["warmup_sessions"]):]
    if not days or days[-1] != as_of:
        raise TrackerError(f"the store has no bar for {as_of}, the list's as-of session")
    panel = data.load_panel(days, cfg, root=root, today=now.date(), rows=rows)
    ref = data.load_reference(root)
    if ref is None:
        raise TrackerError("no reference list in the store")
    allowed, _ = universe.allow_list(ref[0], cfg)
    t = len(days) - 1
    wide = {**cfg, "screen": {**cfg["screen"], "top_n": 10 ** 9}}
    wl = screen.screen(screen.adjust_splits(panel, data.load_splits(root), t), t, wide, allowed)
    n = int(cfg["screen"]["top_n"])
    keys = ("rank", "ticker", "close", "prior_day_high", "prior_day_low", "atr20")
    if [[r[k] for k in keys] for r in wl["rows"][:n]] != [[w[k] for k in keys] for w in report["watchlist"]] \
            or wl["ranking_mode"] != report["ranking_mode"]:
        raise TrackerError(f"the list for {report['for_session']} is not what the store gives for {as_of}: it is not recorded")
    cands = [{**{k: w[k] for k in keys}, "group": tracker.group(w["earnings"]["pre_earnings"]), "post_earnings": "POST_EARNINGS" in w["tags"],
              "tags": list(w["tags"]), "pre_earnings": w["earnings"]["pre_earnings"], "sec_status": w["earnings"]["sec_status"]}
             for w in report["watchlist"]]
    pool = [{k: r[k] for k in keys} for r in wl["rows"][n:]]
    return {"for_session": report["for_session"], "as_of_session": report["as_of_session"], "list_generated_utc": report["generated_utc"],
            "rules_sha256": report["rules_sha256"], "ranking_mode": report["ranking_mode"], "counts": wl["counts"],
            "store_last_session": stored[-1].isoformat(), "source": source, "candidates": cands, "pool": pool}


def snapshot(cfg: Mapping[str, Any], report: Mapping[str, Any], now: datetime, *, root: Path = data.DATA, path: Optional[Path] = None,
             rows: Optional[list[dict[str, Any]]] = None, source: str = "MORNING_RUN", spec: Optional[Path] = None) -> dict[str, Any]:
    """Record the report's list in the ledger, once per session. Off, with the reason, when the tracker may not run."""
    path = PATH if path is None else path
    ok, why = ready(cfg, rows, spec=spec)
    if not ok:
        return {"status": "OFF", "reason": why}
    p = tracker.load()
    session = report["for_session"]
    if any(r["payload"]["for_session"] == session for r in read(path)):
        return {"status": "ALREADY_RECORDED", "for_session": session}
    payload = build_list(cfg, report, now, root=root, rows=rows, source=source)
    row = _append_list(path, payload, now)
    if row is None:
        return {"status": "ALREADY_RECORDED", "for_session": session}
    return {"status": "RECORDED", "for_session": session, "candidates": len(payload["candidates"]),
            "clear": sum(c["group"] == "clear" for c in payload["candidates"]), "pool": len(payload["pool"]),
            "timely": tracker.timely(date.fromisoformat(session), now, date.fromisoformat(payload["store_last_session"]), p),
            "in_rule": tracker.in_rule(payload, p), "hash": row["hash"]}


def keep(now: datetime, path: Optional[Path] = None) -> set[str]:
    """The names of recent lists: the collector stores their bars on a thin day too, so a tracked trade never loses a session."""
    path = PATH if path is None else path
    floor = (now.astimezone(rules.ET).date() - timedelta(days=KEEP_DAYS)).isoformat()
    try:
        rows = read(path)
    except TrackerError:
        return set()
    return {str(x["ticker"]).upper() for r in rows if r["payload"]["for_session"] >= floor
            for x in r["payload"]["candidates"] + r["payload"]["pool"]}


# ------------------------------------------------------------------------------------------------ scoring

def settle(cfg: Mapping[str, Any], now: datetime, *, root: Path = data.DATA, path: Optional[Path] = None,
           rows: Optional[list[dict[str, Any]]] = None, spec: Optional[Path] = None) -> dict[str, Any]:
    """Score every recorded list on the stored bars from the tracker's first session on. Nothing is written."""
    path = PATH if path is None else path
    ok, why = ready(cfg, rows, spec=spec)
    if not ok:
        return {"status": "OFF", "reason": why}
    p = tracker.load()
    recorded = lists(read(path), p)
    first = date.fromisoformat(p["lists"]["first_session"])
    if any(date.fromisoformat(x["for_session"]) < first for x in recorded):
        raise TrackerError(f"the ledger holds a list before {first}: the owner's grant starts there")
    stored = [d for d in data.stored_sessions(root) if d >= first]
    panel = data.load_panel(rules.sessions(first, stored[-1], cfg), cfg, root=root, today=now.date(), rows=rows) if stored and recorded else None
    splits = data.load_splits(root)
    out = tracker.run(recorded, panel, splits, p, cfg)
    through = stored[-1].isoformat() if stored else None
    rep = tracker.report(out, p, now.astimezone(rules.ET).date(), through)
    if not rep["evaluation"]["label"].startswith("RUNNING"):       # neighbours are shown only with the final evaluation
        rep["sensitivity_report_only"] = tracker.sensitivity(recorded, panel, splits, p, cfg)
    return {"status": "ON", "trial": tracker.TRIAL, "scored_through": through, "ledger": verify(path),
            "lists": [{k: x[k] for k in ("for_session", "as_of_session", "recorded_at", "timely", "in_rule", "generated_before_open",
                                         "ranking_mode", "source")} for x in recorded],
            "report": rep, "records": {"top10": out["top10"], "plain": out["plain"]},
            "tracker_config_sha256": tracker.sha(), "rule_module_sha256": file_sha(ROOT / PINNED[1])}


def morning_line(snap: Mapping[str, Any], settled: Optional[Mapping[str, Any]]) -> str:
    """One line for the morning run: what was recorded and how far the sample is. Results are on `scorecard --paper`."""
    if snap["status"] == "OFF":
        return f"Paper tracker: off ({snap['reason']})."
    if snap["status"] == "RECORDED":
        head = (f"Paper tracker: the list for {snap['for_session']} is recorded ({snap['candidates']} names, {snap['clear']} clear, "
                f"{snap['pool']} other uptrend names)" + ("" if snap["timely"] else "; NOT TIMELY, so it is outside the sample")
                + ("" if snap["in_rule"] else "; not ranked by the registered rule, so it is outside the sample") + ".")
    else:
        head = f"Paper tracker: the list for {snap['for_session']} was already recorded."
    if settled and settled.get("status") == "ON":
        e = settled["report"]["evaluation"]
        head += (f" Sample: {e['primary_entries']} of {e['target']} clear-name entries, scored through "
                 f"{settled['scored_through'] or 'no session yet'}. Results: scorecard --paper.")
    return head
