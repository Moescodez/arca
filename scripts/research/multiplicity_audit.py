#!/usr/bin/env python3
"""Validation step 3 (owner approved 2026-11-18): audit of programme-wide multiple testing, REPORTING ONLY. Read-only over the
registry; writes reports/research/multiplicity_audit_v1/audit.json. No verdict is changed.

Audits: family definitions, missing raw p-values (why each is missing), repeated outcomes, and whether each correction suits
the tests it is applied to.

    .venv/bin/python scripts/research/multiplicity_audit.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research.registry_multiplicity import NEVER_RAW, RAW_P_KEYS, account  # noqa: E402

ARM = re.compile(r"RANDOM|BASELINE|BENCHMARK|PLACEBO|DIAGNOSTIC|TWIN|CONTROL|REPLICATION", re.I)
PISH = re.compile(r"^(p|p_.*|.*_p|.*pvalue.*|.*p_value.*)$", re.I)


def keys(x, path=()):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from keys(v, path + (str(k),))
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        yield path, x


def main():
    rows = registry.read_registry()
    acc = account(rows)
    outcomes = defaultdict(list)
    for e in rows:
        if e.get("event_type") == "experiment_outcome":
            outcomes[e.get("experiment_id")].append(e)
    trials = acc["trials"]

    # 1. family definitions
    fam = defaultdict(list)
    for t in trials:
        fam[t["family"]].append(t)
    basis = Counter("spec_sha256" if not str(f).startswith("single:") and len(str(f)) == 64 else "fallback" for f in fam)
    mixed = []
    for f, ts in fam.items():
        arms = [t for t in ts if ARM.search(str(t["strategy_id"]))]
        if arms and len(arms) < len(ts):
            mixed.append({"family": f[:16], "trials": len(ts), "arms": len(arms), "example_arm": arms[0]["strategy_id"],
                          "example_strategy": next(t["strategy_id"] for t in ts if t not in arms)})
    sizes = Counter(min(len(ts), 50) // 1 for ts in fam.values())

    # 2. missing raw p: why
    why = Counter()
    candidates = Counter()
    for t in trials:
        if t["raw_p"] is not None:
            continue
        if t["validity"] in (None, "NO_RESULT"):
            why["no result recorded"] += 1
            continue
        if t["validity"] in ("INVALIDATED", "SUPERSEDED", "WITHDRAWN"):
            why[f"result not current ({t['validity']})"] += 1
            continue
        evs = outcomes.get(t["experiment_id"], [])
        found = [(p, v) for e in evs for p, v in keys(e.get("outcome"))]
        pnames = {p[-1] for p, v in found if PISH.match(p[-1]) and 0 <= v <= 1}
        if not pnames:
            why["outcome has no p-value field (descriptive or economic result only)"] += 1
        elif all(NEVER_RAW.search(n.lower()) for n in pnames):
            why["only adjusted, quantile or post-hoc split p fields"] += 1
        else:
            why["p-like field not in the recognised raw list"] += 1
            for n in pnames:
                if not NEVER_RAW.search(n.lower()) and n not in RAW_P_KEYS:
                    candidates[n] += 1

    # 3. repeated outcomes
    multi = {k: len(v) for k, v in outcomes.items() if len(v) > 1}
    sha_to_exp = defaultdict(set)
    for k, v in outcomes.items():
        for e in v:
            if e.get("result_sha256"):
                sha_to_exp[e["result_sha256"]].add(k)
    shared = {s: sorted(x) for s, x in sha_to_exp.items() if len(x) > 1}
    same_p = []
    for f, ts in fam.items():
        ps = Counter(round(t["raw_p"], 12) for t in ts if t["raw_p"] is not None)
        dup = {p: c for p, c in ps.items() if c > 1 and p < 1}
        if dup:
            same_p.append({"family": f[:16], "trials": len(ts), "repeated_raw_p": dup})

    # 4. appropriateness of each correction
    field = Counter(t["raw_p_field"].split(".")[-1] for t in trials if t["raw_p_field"])
    arms_with_p = [t for t in trials if t["raw_p"] is not None and ARM.search(str(t["strategy_id"]))]
    survivors = [t for t in trials if t["raw_p"] is not None and t["holm_in_family"] < .05]

    out = {"policy": acc["policy"], "reporting_only": True, "verdicts_changed": 0,
           "headline": {k: acc[k] for k in ("registered_trials", "families", "families_with_more_than_one_trial", "trials_with_raw_p",
                                            "trials_surviving_holm_in_family_05", "trials_surviving_programme_bonferroni_05")},
           "family_definitions": {"basis": dict(basis), "families_mixing_benchmark_arms_with_strategies": len(mixed),
                                  "mixed_examples": mixed[:12], "size_distribution": dict(sorted(sizes.items()))},
           "missing_raw_p": {"total": sum(why.values()), "reasons": dict(why.most_common()),
                             "unrecognised_p_like_fields": dict(candidates.most_common(20))},
           "repeated_outcomes": {"experiments_with_more_than_one_outcome": len(multi),
                                 "max_outcomes_for_one_experiment": max(multi.values(), default=0),
                                 "result_hashes_shared_across_experiments": len(shared), "shared_examples": list(shared.items())[:8],
                                 "families_with_identical_raw_p": len(same_p), "identical_p_examples": same_p[:8]},
           "correction_appropriateness": {"raw_p_field_counts": dict(field.most_common()),
                                          "benchmark_or_baseline_arms_with_raw_p": len(arms_with_p),
                                          "holm_in_family_survivors": [{"strategy_id": t["strategy_id"], "raw_p": t["raw_p"],
                                                                        "holm": t["holm_in_family"], "is_arm": bool(ARM.search(str(t["strategy_id"])))}
                                                                       for t in survivors]}}
    d = ROOT / "reports/research/multiplicity_audit_v1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "audit.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
