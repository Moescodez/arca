"""Programme-wide multiple-testing accounting from outcome records and registered family links (owner approved 2026-11-18,
INTEGRITY_REMEDIATION_PLAN.md P3-C). Read-only over the experiment registry.

Why a new module: `experiment_registry.registry_multiple_testing` reads only registration `outcome.p_value`, which no
registration carries, so it corrects nothing (it fails closed). That module is hash-pinned by MNQ-C1 and is not edited.

Rules (fixed in code, versioned):
- Family = the registration's `spec_sha256` (one frozen spec registers its trials together); fallback: its plan hash, then the
  experiment id (a family of one).
- A trial's raw p comes only from its CURRENT result (evidence validity; superseded or invalidated results are never used),
  from the first key found in RAW_P_KEYS order, searched depth-first in the outcome payload.
- Never raw: already-adjusted values (holm*, bonferroni*), quantiles (p05, p25, p75, p95 ...), post-hoc splits (p_long_side,
  p_short_side). They are refused by name, not by value.
- Every registered trial counts in its family's and the programme's denominators, whether or not it has a raw p
  (an untested or unrun trial is still a look). Holm within a family treats a trial without a raw p as p = 1.
"""
from __future__ import annotations

import re
from typing import Any

POLICY_VERSION = "registry_multiplicity_v1"
RAW_P_KEYS = ("p_value", "p_one_sided", "bootstrap_sign_p", "sign_flip_p", "p", "p_one_sided_slip1", "p_A",
              "random_day_p", "placebo_p", "random_p_stress")
NEVER_RAW = re.compile(r"^(holm|bonferroni|adjusted|adj_)|holm|bonferroni|^p\d{2}$|^p_(long|short)_side$")


def _find_raw_p(payload: Any) -> tuple[float | None, str | None]:
    found: dict[str, tuple[float, str]] = {}

    def walk(x, path):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, path + [str(k)])
        elif isinstance(x, (int, float)) and not isinstance(x, bool) and path:
            key = path[-1]
            if key in RAW_P_KEYS and not NEVER_RAW.search(key.lower()) and 0.0 <= float(x) <= 1.0:
                found.setdefault(key, (float(x), ".".join(path)))
    walk(payload, [])
    for key in RAW_P_KEYS:
        if key in found:
            return found[key]
    return None, None


def holm(ps: dict[str, float]) -> dict[str, float]:
    items = sorted(ps.items(), key=lambda kv: kv[1])
    m, run, out = len(items), 0.0, {}
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        out[k] = run
    return out


def account(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Families, denominators and Holm-within-family from the registry rows. Pure function; no I/O."""
    from src.research.research_index import evidence_validity
    validity = evidence_validity(rows)
    by_sha = {}
    for e in rows:
        if e.get("event_type") == "experiment_outcome" and e.get("result_sha256"):
            by_sha.setdefault((e.get("experiment_id"), e.get("result_sha256")), e)
    regs = [e for e in rows if e.get("event_type") == "experiment_registration"]
    trials, families = [], {}
    for r in regs:
        params = r.get("parameters") if isinstance(r.get("parameters"), dict) else {}
        fam = r.get("spec_sha256") or params.get("plan_sha256") or f"single:{r['experiment_id']}"
        v = validity.get(r["experiment_id"], {})
        cur = v.get("current_result")
        event = by_sha.get((r["experiment_id"], cur)) if cur else None
        p, where = _find_raw_p(event.get("outcome")) if event else (None, None)
        t = {"experiment_id": r["experiment_id"], "strategy_id": r.get("strategy_id"), "family": fam,
             "validity": v.get("validity"), "raw_p": p, "raw_p_field": where}
        trials.append(t)
        families.setdefault(fam, []).append(t)
    M = len(trials)
    fam_rows = []
    for fam, ts in families.items():
        adj = holm({t["experiment_id"]: (t["raw_p"] if t["raw_p"] is not None else 1.0) for t in ts})
        for t in ts:
            t["holm_in_family"] = adj[t["experiment_id"]]
            t["bonferroni_programme"] = None if t["raw_p"] is None else min(1.0, t["raw_p"] * M)
        tested = [t for t in ts if t["raw_p"] is not None]
        fam_rows.append({"family": fam, "trials": len(ts), "with_raw_p": len(tested),
                         "min_raw_p": min((t["raw_p"] for t in tested), default=None),
                         "min_holm_in_family": min((t["holm_in_family"] for t in tested), default=None)})
    fam_rows.sort(key=lambda f: -f["trials"])
    return {"policy": POLICY_VERSION, "registered_trials": M, "families": len(families),
            "families_with_more_than_one_trial": sum(f["trials"] > 1 for f in fam_rows),
            "trials_with_raw_p": sum(t["raw_p"] is not None for t in trials),
            "trials_with_current_result": sum(t["validity"] in ("CURRENT", "CORRECTED") for t in trials),
            "trials_surviving_holm_in_family_05": sum(t["raw_p"] is not None and t["holm_in_family"] < .05 for t in trials),
            "trials_surviving_programme_bonferroni_05": sum(t["bonferroni_programme"] is not None and t["bonferroni_programme"] < .05 for t in trials),
            "family_table": fam_rows, "trials": trials}
