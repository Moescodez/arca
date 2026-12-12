#!/usr/bin/env python3
"""Random-entry benchmark qualifications for MNQ-C1 N2 and MES-B3 (validation step 2, owner approved PREPARATION only on
2026-11-18; each exact event needs separate final approval). DRY RUN by default, on a temporary copy of the registry.

    .venv/bin/python scripts/research/propose_benchmark_qualifications.py                    # dry run, both events
    .venv/bin/python scripts/research/propose_benchmark_qualifications.py --write c1 --approved-by "<owner words>"
    .venv/bin/python scripts/research/propose_benchmark_qualifications.py --write b3 --approved-by "<owner words>"

Rule applied (GOLD-G1-STAGE-A-METHOD-DEFECT-1): a benchmark may use only information available at each random decision time.
Append-only research_decision events. Outcomes, verdicts, Holm values and all other records are preserved. No edge is
inferred and nothing about MNQ-C1's frozen rules or forward observation changes. Source hashes are checked before writing.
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

DEFECT = "3a7e2340af28becc7d427359662ad91a76acd187be9fabda7f24c8436fe59699"   # GOLD-G1-STAGE-A-METHOD-DEFECT-1
AUDIT = "docs/research/capability_audit/STEP3_MULTIPLICITY_AND_BENCHMARKS.md"

EVENTS = {
    "c1": {
        "name": "TF-CLAUDE-MNQ-C1-RANDOM-ENTRY-N2-v1-BENCHMARK-LOOKAHEAD-QUALIFICATION-1",
        "instrument": "MNQ",
        "code": ("scripts/run_random_entry_benchmark.py", "dea5c6066c9afc924fc7464391263e7d537dc6f8a6f10a84fc00736aef543990"),
        "refs": {"n2_registration_event_id": "9e88bc236b396f1e12eca9473de25befc970893c4824dc2e7cd1e36698140d99",
                 "n2_experiment_id": "60556a9be2407d03fb0580e302ef4d5ad67061a946f8fec742679eb4c0b984ea",
                 "n2_outcome_event_id": "77e060b1d14d3f62272f7843c46e3e2e51a0a0f635c10cf5ab842ac1e2b674aa",
                 "n2_result_sha256": "0b2e433ad1add552961fd01a3a9a1929ccfacb7c21486e1de1d2ede35baeb4a2",
                 "n1_outcome_event_id_unaffected": "9c7d82af877c9273163adc1ca31eb6774ee3472637f2e9b539fd26edca3b023c",
                 "plan_sha256": "44cbbd531e4bca5d6ecd05831b338b2dcdf132b6f626163b4945cf5955363bd8",
                 "defect_rule_event_id": DEFECT},
        "expect": {"9e88bc236b396f1e12eca9473de25befc970893c4824dc2e7cd1e36698140d99": "experiment_registration",
                   "77e060b1d14d3f62272f7843c46e3e2e51a0a0f635c10cf5ab842ac1e2b674aa": "experiment_outcome"},
        "applies_to_ids": ["TF-CLAUDE-MNQ-C1-RANDOM-ENTRY-N2-v1"],
        "finding": ("N2 gives each random entry C1's actual direction at a time drawn uniformly over 09:50-11:30 ET, independently "
                    "of the signal time (run_random_entry_benchmark.py lines 45, 69, 139). Random entries before the signal therefore "
                    "trade a direction that was not yet known. This borrows later information and breaks the causal-benchmark rule."),
        "consequence": ("N2's BEATS_RANDOM (one-sided p 0.042 at 1 tick; 0.055 at 3 ticks) is not a valid causal test and must not be "
                        "cited as evidence that C1's timing adds value. The direction of the bias is not established. The primary "
                        "N1 benchmark (random direction, random time) is causal and its BEATS_RANDOM (p 0.019) stands, still subject "
                        "to C1's selection as best of 40 configurations. MNQ-C1's frozen rules and forward observation are unchanged."),
        "preserved": "N2 registration, outcome, verdict and Holm value; N1 registration and outcome; every MNQ-C1 record",
    },
    "b3": {
        "name": "TF-CLAUDE-MES-B3-RANDOM-ENTRY-v1-BENCHMARK-LOOKAHEAD-QUALIFICATION-1",
        "instrument": "MES",
        "code": ("scripts/run_b3_random_entry_benchmark.py", "dc839f2ab9cb4682ffe4d711b6b33163137e7fe70320e3b749766a9c4143066c"),
        "refs": {"n2_registration_event_id": "2594ecd61d3cb9cb6e0e428739ddac7b990f99b830e99b4ba43ff46fd584f978",
                 "n2_outcome_event_id": "4f6310e87b9fac13516ade7c7374ae3968125d86a85ce6318273f1f7afa68fc7",
                 "n2_result_sha256": "e325678aabc7603b12e2403848ad28e115fef78d92efaba0049598c0ac270aac",
                 "n1_registration_event_id": "d1202f4877f131db79f75b27bfc4c65c8a47c30861fd390330c21b6d4ee5a1cc",
                 "n1_outcome_event_id": "a2ef2940118590d673800abe6c90dc71d769bac102413de36ed77a55ac01a8a5",
                 "n1_result_sha256": "0e63ce55ce3cc597e601cb3898c6d6c216733d5b2a9bd30f650cec358600c437",
                 "plan_sha256": "e7fd423eb0aea1d1f3787247ce9e04cc4aa83817a1b0dc2fb41889dc69f206c4",
                 "defect_rule_event_id": DEFECT},
        "expect": {"2594ecd61d3cb9cb6e0e428739ddac7b990f99b830e99b4ba43ff46fd584f978": "experiment_registration",
                   "4f6310e87b9fac13516ade7c7374ae3968125d86a85ce6318273f1f7afa68fc7": "experiment_outcome",
                   "d1202f4877f131db79f75b27bfc4c65c8a47c30861fd390330c21b6d4ee5a1cc": "experiment_registration",
                   "a2ef2940118590d673800abe6c90dc71d769bac102413de36ed77a55ac01a8a5": "experiment_outcome"},
        "applies_to_ids": ["TF-CLAUDE-MES-B3-RANDOM-ENTRY-N2-v1", "TF-CLAUDE-MES-B3-RANDOM-ENTRY-N1-v1"],
        "finding": ("Both nulls give each random entry B3's actual direction (run_b3_random_entry_benchmark.py line 134) at a random "
                    "bar in the 09:50-11:30 window of the signal's session. N2 (the primary) samples any bar, so entries before the "
                    "signal trade a direction not yet known: borrowed later information. N1 restricts bars to those whose 15-minute "
                    "trend sign equals that direction, so the direction equals a trend state known at the bar, but the set of eligible "
                    "bars is still chosen by the later signal's direction: a weaker form of the same borrowing."),
        "consequence": ("The verdict DIRECTION_EXPOSURE_EXPLAINS_RESULT (N2 p 0.160; N1 p 0.169; Holm 0.320 for both) rests on "
                        "benchmarks that use later information, so it is not established. B3 is also not shown to beat a causal "
                        "benchmark. B3's state becomes UNRESOLVED: a development-only result (+$2,329 on 89 trades, all from longs) "
                        "with no valid timing benchmark and no independent test. A causal benchmark would be a new registered trial."),
        "preserved": "N1 and N2 registrations, outcomes, verdicts and Holm values; every MES-B3 record",
    },
}


def _sha(path: str) -> str:
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def check_sources(rows, key):
    spec, ids = EVENTS[key], {r.get("event_id"): r for r in rows}
    problems = [f"{k} {v[:12]} is not a {t}" for k, t in spec["expect"].items() for v in [k] if ids.get(v, {}).get("event_type") != t]
    if ids.get(DEFECT, {}).get("name") != "GOLD-G1-STAGE-A-METHOD-DEFECT-1":
        problems.append("rule event mismatch")
    path, want = spec["code"]
    if _sha(path) != want:
        problems.append(f"{path} changed since the audit (sha {_sha(path)[:12]} != {want[:12]})")
    for k in ("n2_result_sha256", "n1_result_sha256"):
        if k in spec["refs"] and not any(r.get("result_sha256") == spec["refs"][k] for r in rows):
            problems.append(f"{k} not found in any outcome")
    if any(r.get("name") == spec["name"] for r in rows):
        problems.append("this qualification already exists (would duplicate)")
    return problems


def event(key, approved_by):
    spec = EVENTS[key]
    payload = {"applies_to_ids": spec["applies_to_ids"], "references": spec["refs"], "state": "REQUIRES_REVIEW",
               "rule": "GOLD-G1-STAGE-A-METHOD-DEFECT-1: benchmarks may use only information available at each random decision time",
               "finding": spec["finding"], "consequence": spec["consequence"], "preserved": spec["preserved"],
               "code": {"path": spec["code"][0], "sha256": spec["code"][1]},
               "source": AUDIT, "source_sha256": _sha(AUDIT)}
    body = ["benchmark-lookahead-qualification", key, spec["refs"]["n2_outcome_event_id"], DEFECT]
    return {"event_id": hashlib.sha256(json.dumps(body).encode()).hexdigest(), "event_type": "research_decision", "name": spec["name"],
            "instrument": spec["instrument"], "payload": payload,
            "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            "source": AUDIT, "approved_by": approved_by, "recorded_at": datetime.now(timezone.utc).isoformat(),
            "broker_execution_enabled": False}


def snapshot():
    from src.paper_execution import forward_versions as fv
    from src.research.research_index import build
    rows = reg.read_registry()
    return {"validity": {r["experiment_id"]: (r["validity"], r["latest_status"]) for r in build(rows)},
            "multiple_testing": reg.registry_multiple_testing(), "forward_v2": sorted(fv.registrations(rows, fv.V2))}


def dry_run():
    real = Path(reg.PATH)
    real_sha = hashlib.sha256(real.read_bytes()).hexdigest()
    tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
    shutil.copy2(real, tmp)
    reg.PATH = tmp
    out = {}
    try:
        for key in EVENTS:
            problems = check_sources(reg.read_registry(), key)
            if problems:
                out[key] = {"REFUSED": problems}
                continue
            before = snapshot()
            ev = event(key, "DRY RUN (not approved)")
            reg.append_event(ev)
            after = snapshot()
            ok, prev = True, "0" * 64
            for line in tmp.read_text().splitlines():
                row = json.loads(line)
                ok &= row["previous_checksum"] == prev and reg._hash({k: v for k, v in row.items() if k != "event_checksum"}) == row["event_checksum"]
                prev = row["event_checksum"]
            changed = {k: (before["validity"].get(k), after["validity"].get(k)) for k in after["validity"]
                       if before["validity"].get(k) != after["validity"].get(k)}
            out[key] = {"event": {k: v for k, v in ev.items() if k != "recorded_at"}, "chain_valid_after_append": ok,
                        "validity_changes": changed, "duplicate_refused_after_append": bool(check_sources(reg.read_registry(), key)),
                        "multiple_testing_unchanged": before["multiple_testing"] == after["multiple_testing"],
                        "mnq_c1_forward_v2_unchanged": before["forward_v2"] == after["forward_v2"]}
    finally:
        reg.PATH = real
    out["real_registry_untouched"] = hashlib.sha256(real.read_bytes()).hexdigest() == real_sha
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", choices=sorted(EVENTS))
    ap.add_argument("--approved-by")
    a = ap.parse_args()
    if a.write:
        problems = check_sources(reg.read_registry(), a.write)
        if problems or not a.approved_by:
            print("REFUSED:", problems or "--write needs --approved-by with the owner's approval words")
            return 1
        ev = event(a.write, a.approved_by)
        print(json.dumps({"written": bool(reg.append_event(ev)), "event_id": ev["event_id"]}, indent=1))
        return 0
    print(json.dumps(dry_run(), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
