#!/usr/bin/env python3
"""Run wrapper for the registered TF-GOLD-IMOM-SETTLE-v1 (amendment TF-GOLD-IMOM-SETTLE-v1-RUNNER-AMENDMENT-1).

    .venv/bin/python scripts/gold/imom_v1_run.py --record-amendment     # once, before any run
    .venv/bin/python scripts/gold/imom_v1_run.py --run --approved DATE  # the single run, with the owner's go-ahead
    .venv/bin/python scripts/gold/imom_v1.py --verify                   # verification, unchanged

Defect found after registration and before any run or data access: the registered runner compares build_plan(), which
holds tuples (the stage windows), with registration.json, where JSON stored them as lists, so `build_plan() != plan`
is always true and the registered run refuses to start. scripts/gold/imom_v1.py stays exactly as registered (its hash
is in the registered plan). This wrapper changes one thing: it compares the JSON forms of the two plans, then calls
the registered run() unchanged. The spec, data, rules, analysis, seeds and every registered source are unchanged.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import imom_v1 as registered  # noqa: E402
from src.backtest.gold import registry_events as events  # noqa: E402

AMENDMENT = "TF-GOLD-IMOM-SETTLE-v1-RUNNER-AMENDMENT-1"
SELF = "scripts/gold/imom_v1_run.py"


def normalized(value):
    return json.loads(json.dumps(value, sort_keys=True, default=str))


def own_sha() -> str:
    return hashlib.sha256((ROOT / SELF).read_bytes()).hexdigest()


def amendment_payload(plan: dict) -> dict:
    return {"trial": registered.spec.TRIAL, "state": "UNRUN: no bar, signal, trade or return computed",
            "defect": "The registered runner compares build_plan() (tuples) with registration.json (JSON lists), so run() always refuses",
            "found_by": "tests/test_gold_imom_runner.py, synthetic minutes only, before any run",
            "fix": "Compare the JSON forms of the two plans in a separate wrapper; then call the registered run() unchanged",
            "registered_plan_sha256": events.digest(plan), "registered_runner_sha256": plan["sources"]["scripts/gold/imom_v1.py"],
            "wrapper": SELF, "wrapper_sha256": own_sha(),
            "unchanged": "spec, admissions, rules, engine, analysis, seeds, thresholds and every registered source file",
            "approved": "owner approved registration 2026-11-06; this amendment fixes a runner defect only and needs no new trial"}


def check(plan: dict) -> None:
    if normalized(registered.build_plan()) != plan:
        raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
    rec = events.require("research_decision", AMENDMENT)["payload"]
    if rec["wrapper_sha256"] != own_sha() or rec["registered_plan_sha256"] != events.digest(plan):
        raise SystemExit("⚠️ This wrapper or the plan differs from the recorded amendment")


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--record-amendment", action="store_true")
    g.add_argument("--run", action="store_true")
    ap.add_argument("--approved")
    a = ap.parse_args()
    plan = json.loads((registered.OUT / "registration.json").read_text())
    if a.record_amendment:
        if (registered.OUT / "results.json").exists():
            raise SystemExit("⚠️ Results exist; an amendment can no longer be recorded")
        if normalized(registered.build_plan()) != plan:
            raise SystemExit("⚠️ Code, data or spec differs from the registered plan")
        events.record("research_decision", AMENDMENT, amendment_payload(plan), source=SELF)
        print(f"✅ Recorded {AMENDMENT}. Nothing run.")
        return 0
    if not a.approved:
        raise SystemExit("⚠️ The run needs the owner's go-ahead: --approved YYYY-MM-DD")
    check(plan)
    original = registered.build_plan
    registered.build_plan = lambda: normalized(original())   # the one change: JSON-form comparison inside the registered run()
    registered.run(a.approved)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
