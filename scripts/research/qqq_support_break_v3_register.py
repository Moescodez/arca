"""Register QQQ-SUPPORT-BREAK-v3 (one registration per level family x question). Append-only.

Dry run by default (prints the exact rows); `--apply` writes them after owner approval. Needs the frozen
SPEC_v3.json and its .sha256, and the audit decision QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1 in the registry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as REG  # noqa: E402

SPEC = ROOT / "docs/research/qqq_support_break/SPEC_v3.json"
PREFIX = "QQQ-SUPPORT-BREAK-v3-"
AUDIT = "QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1"


def rows_for(spec: dict, h: str, have: set) -> list:
    rows = []
    for sid in spec["registry_ids"]:
        if not sid.startswith(PREFIX):
            raise SystemExit(f"unexpected id {sid}")
        if sid in have:
            raise SystemExit(f"already registered {sid}")
        rows.append({"hypothesis": spec["question"] + f" Registration {sid[len(PREFIX):]}.", "strategy_id": sid, "spec_sha256": h,
                     "parameters": {"plan_sha256": h, "corrects": AUDIT,
                                    "pre_registration_reads": ("QQQ bars read by phases 1-2 and by v2-TV, which ran once and whose levels, "
                                                               "touches, features and outcomes were seen. v3 changes only audit items 1, 5 "
                                                               "and 19, fixed from the code audit before any v3 figure was computed.")},
                     "instrument": "QQQ (+ VIX context)", "timeframe": "5m/1h/1D", "status": "REGISTERED_AFTER_PRIOR_VERSION_RESULTS",
                     "partition": "exploration: QQQ 2024-11-04..2026-11-26 (consumed by phases 1-2 and v2-TV; 2026 under owner release); model time split at 2026-01-01; proof only forward",
                     "timestamp": "2026-11-29T00:00:00+00:00", "source": "docs/research/qqq_support_break/SPEC_v3.json"})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if not SPEC.exists():
        raise SystemExit("SPEC_v3.json not frozen yet")
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v3.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    reg = REG.read_registry()
    if not any(r.get("name") == AUDIT for r in reg):
        raise SystemExit(f"{AUDIT} missing from the registry")
    rows = rows_for(json.loads(SPEC.read_text()), h, {r.get("strategy_id") for r in reg})
    if not a.apply:
        print(json.dumps(rows, indent=1))
        print(f"\nDRY RUN: {len(rows)} registrations, nothing written. Re-run with --apply after approval.")
        return 0
    for r in rows:
        if not REG.register_experiment(**r):
            raise SystemExit("not written")
    print("written", len(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
