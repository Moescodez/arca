#!/usr/bin/env python3
"""Arca Intelligence for the MNQ-C1 paper lane: decision memory, research notes and the daily research report.

Research-intelligence lane. It reads the production lane (journals, reports, evaluation, HEALTH.json, the collector's
status) and writes only under reports/paper/intelligence/<group>/. It never runs, changes or re-decides the strategy.

    .venv/bin/python scripts/paper/c1_intelligence.py --daily                       # forward v2 (the daily agent runs this)
    .venv/bin/python scripts/paper/c1_intelligence.py --verify                      # independent re-derivation and hash check
    .venv/bin/python scripts/paper/c1_intelligence.py --daily  --rehearsal reports/paper/rehearsal/<stamp>   # SYNTHETIC demo
    .venv/bin/python scripts/paper/c1_intelligence.py --verify --rehearsal reports/paper/rehearsal/<stamp>

Exit 0 on success, 3 when a stored memory record would change (MemoryConflict: never overwritten), 4 when --verify finds
a mismatch.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/paper"))

from src.paper_execution import decision_memory as dm, research_intelligence as ri  # noqa: E402

INTEL = ROOT / "reports/paper/intelligence"
RUN_NAMES = ("c1_s1", "c1_s3", "control_s1")


def rel(p) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str) + "\n")
    tmp.replace(path)


# ---- sources ------------------------------------------------------------------------------------------------------
def forward_source() -> dict:
    import forward_c1 as fc
    from forward_eod import load_raw
    from src.research.prospective_futures_collector import _normalize

    def bars_for(contract, session):
        df, problems = _normalize(load_raw(contract, session), contract, date.fromisoformat(session))
        return df
    return {"group": "TF-PAPER-MNQ-C1-v2", "category": "FORWARD", "folder": fc.OUT, "bars_for": bars_for, "status": fc.status,
            "health": ROOT / "reports/paper/forward/HEALTH.json"}


def rehearsal_source(folder: Path) -> dict:
    import rehearse_c1 as rh
    from src.research.prospective_futures_collector import _normalize
    rows, load = rh.sessions_and_loader(folder / "data")

    def bars_for(contract, session):
        df, problems = _normalize(load(contract, session), contract, date.fromisoformat(session))
        return df

    def status():
        log = (folder / "one_pass/PROCESSING_LOG.jsonl").read_text().splitlines()
        last = json.loads(log[-1]) if log else {}
        return {"collector_state": {"status": "SYNTHETIC (no collector)"}, "latest_admitted_session": last.get("latest_session"),
                "fresh": None, "kill_switch": (folder / "KILL").exists(), "protocol": (folder / "one_pass/FORWARD_CONFIG.json").exists(),
                "processed_at": last.get("processed_at")}
    return {"group": "REHEARSAL-SYNTHETIC-C1", "category": "SYNTHETIC", "folder": folder / "one_pass", "bars_for": bars_for,
            "status": status, "health": None, "rehearsal": str(folder.relative_to(ROOT))}


# ---- build ----------------------------------------------------------------------------------------------------------
def derive(src: dict) -> list[dict]:
    recs = []
    for run in RUN_NAMES:
        d = Path(src["folder"]) / run
        if (d / "journal.jsonl").exists() and (d / "report.json").exists():
            for r in dm.build_run(d, category=src["category"], bars_for=src["bars_for"]):
                r["source"]["run_dir"] = rel(r["source"]["run_dir"])
                r["run"] = run
                recs.append(r)
    return recs


def quality(src: dict, evaluation: dict | None, stage: str | None) -> list[str]:
    if src["category"] == "SYNTHETIC":
        return ["SYNTHETIC"]
    if not evaluation:
        return ["WARM-UP ONLY"] if stage and "warm-up" in stage else ["NO EVALUATION DATA YET"]
    labels = ["PROSPECTIVE PAPER EVALUATION (end-of-day delayed data)"]
    if evaluation.get("label") == "INSUFFICIENT_SAMPLE" or evaluation.get("verdict") == "INSUFFICIENT_EVIDENCE":
        labels.append("INSUFFICIENT SAMPLE")
    labels.append(f"protocol verdict {evaluation.get('verdict')} ({evaluation.get('label')}); interim and final eligibility per FORWARD_PROTOCOL_v2")
    return labels


def health_view(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    h = json.loads(path.read_text())
    items = {i.get("check"): {"level": i.get("level"), "detail": i.get("detail")} for i in h.get("items", [])}
    return {"checked_at": h.get("checked_at"), "overall": h.get("overall"), "run_allowed": h.get("run_allowed"),
            "forward_stage": (items.get("forward_stage") or {}).get("detail"), "warnings_or_failures":
            {k: v for k, v in items.items() if v.get("level") != "OK"}}


def session_activity(recs: list[dict], session: str | None) -> dict:
    day = [r for r in recs if r["knew_then"]["session"] == session]
    signals = sorted({r["knew_then"]["signal"]["signal_id"] for r in day})
    trades = [r for r in day if r["learned_afterward"].get("exit_reason")]
    return {"session": session, "signals": len(signals), "decisions": len(day),
            "accepted": sum(r["knew_then"]["decision"]["accepted"] for r in day),
            "rejected": [{"decision_id": r["decision_id"], "reasons": r["knew_then"]["decision"]["reasons"]} for r in day if not r["knew_then"]["decision"]["accepted"]],
            "trades": [{"decision_id": r["decision_id"], "run": r.get("run"), "arm": r["knew_then"]["risk"]["reward_multiple"],
                        "entry_et": r["learned_afterward"]["entry_et"], "exit_et": r["learned_afterward"]["exit_et"],
                        "exit_reason": r["learned_afterward"]["exit_reason"], "gross_usd": r["learned_afterward"]["gross_usd"],
                        "fees_usd": r["learned_afterward"]["fees_usd"], "net_usd": r["learned_afterward"]["net_usd"],
                        "r_multiple": r["learned_afterward"]["r_multiple"], "classification": r["classification"]} for r in trades],
            "net_usd": round(sum(r["learned_afterward"]["net_usd"] for r in trades), 2),
            "fees_usd": round(sum(r["learned_afterward"]["fees_usd"] for r in trades), 2)}


def narrative(src, stage, act, notes, compliance_ok) -> list[str]:
    lines = []
    if src["category"] == "FORWARD" and not act["decisions"]:
        lines.append(f"No C1 decision for this session. {stage or 'Stage unknown'}. Before the evaluation boundary the frozen run "
                     "refuses with nothing to evaluate, so no trade can exist; nothing is inferred about the market")
        return lines
    lines.append(f"Signals recognised: {act['signals']}; arm decisions: {act['decisions']} ({act['accepted']} accepted, {len(act['rejected'])} rejected)")
    if act["rejected"]:
        lines.append("Rejections came from the frozen policy: " + "; ".join(sorted({r for x in act["rejected"] for r in x["reasons"]}) or {"(no reason recorded)"}))
    if act["trades"]:
        lines.append(f"Closed trades: {len(act['trades'])}, net ${act['net_usd']:.2f} after ${act['fees_usd']:.2f} fees; exits: "
                     + ", ".join(f"{t['arm']} {t['exit_reason']}" for t in act["trades"]))
    lines.append("Every decision followed the frozen protocol checks" if compliance_ok else "A compliance check failed: see the decision records")
    warn = notes["observations"].get("sample_warning")
    lines.append(warn or "Sample above the pattern threshold; patterns remain observations until separately tested")
    return lines


def daily(src: dict) -> dict:
    out_dir = INTEL / src["group"]
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)        # one writer at a time; a second run fails immediately
        recs = derive(src)
        stored = dm.store(out_dir / dm.STORE_NAME, recs)
        memory = dm.read_store(out_dir / dm.STORE_NAME)
        folder = Path(src["folder"])
        evaluation = json.loads((folder / "evaluation.json").read_text()) if (folder / "evaluation.json").exists() else None
        from src.research.experiment_registry import read_registry
        trials = sum(r["event_type"] == "experiment_registration" for r in read_registry())
        notes = ri.analyze(memory, evaluation, registry_trials=trials)
        notes.update(group=src["group"], category=src["category"], memory_records=len(memory))
        write(out_dir / "RESEARCH_NOTES.json", notes)
        status = src["status"]()
        health = health_view(src["health"])
        stage = health.get("forward_stage")
        session = status.get("latest_admitted_session") or (max((r["knew_then"]["session"] for r in memory), default=None))
        if src["category"] == "SYNTHETIC":
            session = max((r["knew_then"]["session"] for r in memory), default=session)
        act = session_activity(memory, session)
        compliance_ok = all(all(r["compliance"].values()) for r in memory)
        daily_report = (folder / "DAILY_REPORT.json")
        report = {
            "schema": "arca_intelligence_daily_v1", "group": src["group"], "category": src["category"], "session": session,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "research_quality": quality(src, evaluation, stage),
            "operational": {"collector": status.get("collector_state"), "latest_admitted_session": status.get("latest_admitted_session"),
                            "fresh": status.get("fresh"), "sessions_behind": status.get("sessions_behind"),
                            "kill_switch": status.get("kill_switch"), "protocol_present": status.get("protocol"),
                            "health": health, "journals": sorted({r.get("run") for r in memory}),
                            "journal_verification": "every journal hash chain re-verified while building memory" if memory else "no journal yet"},
            "trading_activity": act,
            "cumulative": {"protocol_daily_report": json.loads(daily_report.read_text()).get("strategy_view") if daily_report.exists() else None,
                           "random_control": (evaluation or {}).get("H2_vs_control")},
            "intelligence": narrative(src, stage, act, notes, compliance_ok),
            "emerging_hypotheses": [{"id": p["id"], "title": p["title"], "classification": p["classification"]} for p in notes["proposals"]],
            "memory": {**stored, "path": rel(stored["path"])}, "evidence": {"memory_store": rel(out_dir / dm.STORE_NAME),
                                           "notes": rel(out_dir / "RESEARCH_NOTES.json"),
                                           "production_folder": rel(folder)},
            "verdict_policy": "No profitability verdict before the preregistered criteria are met; the protocol's own evaluation is quoted as given"}
        if src.get("rehearsal"):
            report["evidence"]["rehearsal"] = src["rehearsal"]
        name = session or datetime.now(timezone.utc).date().isoformat()
        write(out_dir / "daily" / f"{name}.json", report)
        (out_dir / "daily" / f"{name}.md").write_text(render(report))
        write(out_dir / "LATEST.json", {"daily": f"daily/{name}.json", "sha256": sha_file(out_dir / "daily" / f"{name}.json")})
        return report


def render(r: dict) -> str:
    a, o = r["trading_activity"], r["operational"]
    lines = [f"# Arca Intelligence daily report: {r['group']}, session {r['session']}", "",
             f"**Research quality:** {'; '.join(r['research_quality'])}", "",
             "## Operational", f"- Collector: {o['collector']}", f"- Latest admitted session: {o['latest_admitted_session']} (fresh: {o['fresh']})",
             f"- Kill switch: {o['kill_switch']}; protocol present: {o['protocol_present']}",
             f"- Health: {o['health'].get('overall')} ({o['health'].get('forward_stage')})", f"- Journals: {o['journal_verification']}", "",
             "## Trading activity", f"- Signals: {a['signals']}; decisions: {a['decisions']} ({a['accepted']} accepted, {len(a['rejected'])} rejected)",
             f"- Closed trades: {len(a['trades'])}; net ${a['net_usd']:.2f}; fees ${a['fees_usd']:.2f}", ""]
    for t in a["trades"]:
        lines.append(f"  - {t['run']} {t['arm']}: {t['entry_et']} -> {t['exit_et']} {t['exit_reason']}, net ${t['net_usd']:.2f} ({t['r_multiple']}R), {t['classification']}")
    lines += ["", "## What Arca recognised and did"] + [f"- {x}" for x in r["intelligence"]]
    lines += ["", "## Emerging hypotheses (not validated)"] + [f"- {h['id']}: {h['title']} [{h['classification']}]" for h in r["emerging_hypotheses"]]
    lines += ["", f"_{r['verdict_policy']}._", ""]
    return "\n".join(lines)


def verify(src: dict) -> int:
    out_dir = INTEL / src["group"]
    problems = []
    try:
        stored = {r["decision_id"]: r for r in dm.read_store(out_dir / dm.STORE_NAME)}   # chain, hashes and seals
    except dm.MemoryConflict as exc:
        print(json.dumps({"verified": False, "problems": [str(exc)]}, indent=1))
        return 4
    fresh = {r["decision_id"]: r for r in derive(src)}
    strip = lambda r: {k: v for k, v in r.items() if k not in ("source",)}    # noqa: E731
    for k, r in fresh.items():
        if k not in stored:
            problems.append(f"not yet stored: {k}")
        elif dm.sha(strip(r)) != dm.sha(strip(stored[k])):
            problems.append(f"differs from stored: {k}")
    for k in set(stored) - set(fresh):
        problems.append(f"stored but no longer derivable from the journals: {k}")
    latest = out_dir / "LATEST.json"
    if latest.exists():
        meta = json.loads(latest.read_text())
        if sha_file(out_dir / meta["daily"]) != meta["sha256"]:
            problems.append("latest daily report does not match its hash")
        rep = json.loads((out_dir / meta["daily"]).read_text())
        day = [r for r in stored.values() if r["knew_then"]["session"] == rep["session"]]
        if rep["trading_activity"]["decisions"] != len(day):
            problems.append("daily report decision count differs from the memory")
    print(json.dumps({"verified": not problems, "group": src["group"], "records_checked": len(fresh), "problems": problems[:20]}, indent=1))
    return 0 if not problems else 4


def main() -> int:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--daily", action="store_true")
    g.add_argument("--verify", action="store_true")
    p.add_argument("--rehearsal", type=Path)
    a = p.parse_args()
    src = rehearsal_source((ROOT / a.rehearsal).resolve()) if a.rehearsal else forward_source()
    if a.verify:
        return verify(src)
    try:
        r = daily(src)
    except dm.MemoryConflict as exc:
        print(json.dumps({"refused": str(exc)}))
        return 3
    print(json.dumps({"group": r["group"], "session": r["session"], "quality": r["research_quality"],
                      "decisions": r["trading_activity"]["decisions"], "trades": len(r["trading_activity"]["trades"]), "memory": r["memory"]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
