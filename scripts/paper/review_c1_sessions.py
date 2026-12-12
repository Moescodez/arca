#!/usr/bin/env python3
"""Per-session review of the MNQ-C1 forward journals: hash chains, report consistency, and the frozen risk controls
(src/paper_execution/session_audit.py). Read-only except for its two outputs.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/review_c1_sessions.py            # active protocol (v2)
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/review_c1_sessions.py --no-write

Writes SESSION_REVIEW.json and SESSION_REVIEW.md into the protocol folder once journals exist. Exit 0: every check
passed, or nothing to review yet (warm-up). Exit 4: a check failed. Opens no price data and changes no journal.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forward_eod import forward_sessions  # noqa: E402

from src.paper_execution import forward, session_audit  # noqa: E402
from src.paper_execution import forward_versions as fv  # noqa: E402
from src.paper_execution.journal import Journal  # noqa: E402
from src.paper_execution.report import build  # noqa: E402


def review(out: Path, ledger_rows: list[dict]) -> dict:
    config = json.loads((out / "FORWARD_CONFIG.json").read_text())
    calendar = forward.load_calendar(out / config["calendar"]["file"])["scheduled_sessions"]
    log = (out / "PROCESSING_LOG.jsonl").read_text().splitlines() if (out / "PROCESSING_LOG.jsonl").exists() else []
    last = json.loads(log[-1]) if log else {}
    refused = [r[0] for r in last.get("refused", [])]
    evaluation = session_audit.expected_evaluation(ledger_rows, config, refused)
    result = {"schema": "arca_c1_session_review_v1", "group": config["group"],
              "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "last_processed": last.get("processed_at"), "latest_session": last.get("latest_session"),
              "expected_evaluation_sessions": evaluation, "refused_by_feed": last.get("refused", []), "runs": {}}
    for run_name, spec in forward.RUNS.items():
        journal = out / run_name / "journal.jsonl"
        if not journal.exists():
            result["runs"][run_name] = {"ok": False, "checks": [{"check": "journal", "ok": False, "detail": "missing"}]}
            continue
        try:
            Journal(journal).rows()                                   # every checksum link and ledger transition
            chain = {"check": "hash_chain", "ok": True, "detail": "every checksum link and ledger transition verified"}
        except Exception as exc:                                       # reported, never repaired
            result["runs"][run_name] = {"ok": False, "checks": [{"check": "hash_chain", "ok": False,
                                                                 "detail": f"{type(exc).__name__}: {exc}"}]}
            continue
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        stored = json.loads((out / run_name / "report.json").read_text())
        rebuilt = build(journal)
        consistent = {"check": "report_matches_journal", "ok": rebuilt["report_sha256"] == stored["report_sha256"],
                      "detail": "report.json is exactly what the journal implies"
                      if rebuilt["report_sha256"] == stored["report_sha256"] else "report.json differs from a rebuild"}
        run = session_audit.audit_run(rows, rebuilt, config, run_name, slip_ticks=spec["slip"],
                                      config_sha256=forward.sha(out / "FORWARD_CONFIG.json"), calendar=calendar,
                                      evaluation=evaluation)
        run["checks"] = [chain, consistent] + run["checks"]
        run["ok"] = all(c["ok"] for c in run["checks"])
        result["runs"][run_name] = run
    result["ok"] = all(r["ok"] for r in result["runs"].values())
    return result


def render(r: dict) -> str:
    out = [f"# Session review: {r['group']}", "",
           f"Reviewed {r['reviewed_at']}; last processed {r['last_processed']} (latest session {r['latest_session']}). "
           f"**{'ALL CHECKS PASSED' if r['ok'] else 'CHECK FAILED'}**", "",
           "| Run | Check | Result | Detail |", "|---|---|---|---|"]
    for name, run in r["runs"].items():
        out += [f"| {name} | {c['check']} | {'PASS' if c['ok'] else 'FAIL'} | {c['detail']} |" for c in run["checks"]]
    out += ["", "| Session | Run | Arm | Trades | Net USD | R | Accepted | Refused | Risk events |", "|---|---|---|---|---|---|---|---|---|"]
    for name, run in r["runs"].items():
        for day in run.get("sessions", []):
            for arm, a in day["arms"].items():
                out.append(f"| {day['session']} | {name} | {arm} | {a['trades']} | {a['net_usd']:.2f} | {a['r']} | "
                           f"{a['accepted']} | {a['refused'] or ''} | {', '.join(a['risk_events'])} |")
    return "\n".join(out) + "\n"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--group", choices=sorted(fv.PROTOCOLS), default=fv.ACTIVE)
    a = p.parse_args()
    out = fv.folder(a.group)
    if not (out / "FORWARD_CONFIG.json").exists():
        print(json.dumps({"status": "NO_PROTOCOL"}))
        return 0
    if not any((out / run / "journal.jsonl").exists() for run in forward.RUNS):
        print(json.dumps({"status": "WAITING", "detail": "no journal yet: nothing has been evaluated"}))
        return 0
    config = json.loads((out / "FORWARD_CONFIG.json").read_text())
    result = review(out, forward_sessions(config["product"]))
    if not a.no_write:
        for name, text in (("SESSION_REVIEW.json", json.dumps(result, indent=2) + "\n"), ("SESSION_REVIEW.md", render(result))):
            tmp = out / f".{name}.tmp"
            tmp.write_text(text)
            os.replace(tmp, out / name)
    for name, run in result["runs"].items():
        for c in run["checks"]:
            print(f"{'PASS' if c['ok'] else 'FAIL'}  {name:<10} {c['check']:<34} {c['detail']}")
    print("ALL CHECKS PASSED" if result["ok"] else "CHECK FAILED")
    return 0 if result["ok"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
