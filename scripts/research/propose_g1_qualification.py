#!/usr/bin/env python3
"""G1 closure qualification (remediation P3-A, owner approved steps 1-5 on 2026-11-18; the exact event needs final approval).
DRY RUN by default, on a temporary copy of the registry.

    .venv/bin/python scripts/research/propose_g1_qualification.py                      # dry run
    .venv/bin/python scripts/research/propose_g1_qualification.py --write --approved-by "<owner words>"   # after approval

Records that G1's gate status CLOSED_NO_TIMING_EDGE rests on the Stage A random benchmark that the registry later marked
look-ahead defective, so G1 is UNRESOLVED. Append-only: the outcome, disposition (FURTHER_TESTING_JUSTIFIED), gate statuses
and the Stage A result are all preserved. No edge is inferred. The name links exactly to TF-GOLD-SESSION-G1-v1 with a
LOOKAHEAD kind, so the read-only validity lookup shows G1 as REQUIRES_REVIEW.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as reg  # noqa: E402

NAME = "TF-GOLD-SESSION-G1-v1-BENCHMARK-LOOKAHEAD-QUALIFICATION-1"
REF = {"g1_experiment_id": "f388bc25b53c1d29a7183e2a65cc43e1e1135166b281b96de2586124ab463f8b",
       "g1_outcome_event_id": "a799bf4585c50a6cd375a14a0cc40e2045db9b230c2fc8b9f5c104dc78aa85a4",
       "g1_result_sha256": "ad490583f4e7b4dab42314794b7f8a3d7ff122e99e797e9de6765bebf10110d1",
       "g1_disposition_event_id": "605f42171ed30f882c204c0f82a588dc46aa8360e3baeaa1846f95a7ff5090e8",
       "qualified_gate_status_event_id": "4e36b9d843a7f66abde3872858603dba93061e4a730b46e88f7d2a2736831c72",
       "stage_a_disposition_event_id": "ac45cfebabb21ee47d20009fa40983e260159ae8a221f79dd61efce41f09cbbc",
       "defect_event_id": "3a7e2340af28becc7d427359662ad91a76acd187be9fabda7f24c8436fe59699"}
SOURCE = "docs/research/capability_audit/INTEGRITY_REMEDIATION_PLAN.md"


def check_sources(rows):
    ids = {r.get("event_id"): r for r in rows}
    problems = [f"{k} {v[:12]} not found" for k, v in REF.items() if k.endswith("event_id") and v not in ids]
    if ids.get(REF["qualified_gate_status_event_id"], {}).get("status") != "CLOSED_NO_TIMING_EDGE":
        problems.append("the qualified gate status is not CLOSED_NO_TIMING_EDGE")
    if ids.get(REF["defect_event_id"], {}).get("name") != "GOLD-G1-STAGE-A-METHOD-DEFECT-1":
        problems.append("defect event mismatch")
    if any(r.get("name") == NAME for r in rows):
        problems.append("this qualification already exists (would duplicate)")
    return problems


def event(approved_by):
    payload = {"applies_to": "TF-GOLD-SESSION-G1-v1", "references": REF, "state": "UNRESOLVED",
               "finding": ("G1's gate status CLOSED_NO_TIMING_EDGE (2026-11-04) rests on the Stage A random-entry benchmark, which "
                           "GOLD-G1-STAGE-A-METHOD-DEFECT-1 later recorded as look-ahead defective (random entries before G1's signal "
                           "time traded the breakout direction before it was known; must not be cited as a fair comparison). The "
                           "closure was not revisited."),
               "consequence": ("G1 is UNRESOLVED: a positive development-only result (83 trades, +$805) with no valid benchmark "
                               "and no independent test. No edge is inferred and no closure is asserted. A causal benchmark would be "
                               "a new registered trial."),
               "preserved": "G1 outcome, disposition FURTHER_TESTING_JUSTIFIED, both gate statuses and the Stage A result are unchanged",
               "source": SOURCE, "source_sha256": hashlib.sha256((ROOT / SOURCE).read_bytes()).hexdigest()}
    body = ["g1-benchmark-lookahead-qualification", REF["qualified_gate_status_event_id"], REF["defect_event_id"]]
    return {"event_id": hashlib.sha256(json.dumps(body).encode()).hexdigest(), "event_type": "research_decision", "name": NAME,
            "instrument": "MGC", "payload": payload, "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            "source": SOURCE, "approved_by": approved_by, "recorded_at": datetime.now(timezone.utc).isoformat(),
            "broker_execution_enabled": False}


def snapshot():
    from src.paper_execution import forward_versions as fv
    from src.research.research_index import build
    rows = reg.read_registry()
    return {"validity": {r["experiment_id"]: (r["validity"], r["latest_status"]) for r in build(rows)},
            "multiple_testing": reg.registry_multiple_testing(), "forward_v2": sorted(fv.registrations(rows, fv.V2))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--approved-by")
    a = ap.parse_args()
    problems = check_sources(reg.read_registry())
    if problems:
        print("REFUSED:", problems)
        return 1
    if a.write:
        if not a.approved_by:
            print("REFUSED: --write needs --approved-by with the owner's approval words")
            return 1
        ev = event(a.approved_by)
        print(json.dumps({"written": bool(reg.append_event(ev)), "event_id": ev["event_id"]}, indent=1))
        return 0
    real = Path(reg.PATH)
    real_sha = hashlib.sha256(real.read_bytes()).hexdigest()
    tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
    shutil.copy2(real, tmp)
    reg.PATH = tmp
    try:
        before = snapshot()
        ev = event("DRY RUN (not approved)")
        reg.append_event(ev)
        after = snapshot()
        ok, prev = True, "0" * 64
        for line in tmp.read_text().splitlines():
            row = json.loads(line)
            ok &= row["previous_checksum"] == prev and reg._hash({k: v for k, v in row.items() if k != "event_checksum"}) == row["event_checksum"]
            prev = row["event_checksum"]
        duplicate_refused = bool(check_sources(reg.read_registry()))
    finally:
        reg.PATH = real
    changed = {k: (before["validity"].get(k), after["validity"].get(k)) for k in after["validity"] if before["validity"].get(k) != after["validity"].get(k)}
    print(json.dumps({"event": {k: v for k, v in ev.items() if k != "recorded_at"}, "chain_valid_after_append": ok,
                      "validity_changes": changed, "duplicate_refused_after_append": duplicate_refused,
                      "multiple_testing_unchanged": before["multiple_testing"] == after["multiple_testing"],
                      "mnq_c1_forward_v2_unchanged": before["forward_v2"] == after["forward_v2"],
                      "real_registry_untouched": hashlib.sha256(real.read_bytes()).hexdigest() == real_sha}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
