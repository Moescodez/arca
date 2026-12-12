"""Register MNQ-QQQFLOW-SUPPORT-v1: six trials (H1-H6), Holm family, before the owner's discovery run. Append-only.

    .venv/bin/python scripts/research/mnq_qqqflow_register.py            # dry run
    .venv/bin/python scripts/research/mnq_qqqflow_register.py --apply    # write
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

SPEC = ROOT / "docs/research/qqq_support_flow/SPEC_v1.json"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    have = {r.get("strategy_id") for r in REG.read_registry() if r.get("event_type") == "experiment_registration"}
    rows = []
    for sid in spec["registry_ids"]:
        if sid in have:
            raise SystemExit(f"already registered {sid}")
        hyp = spec["hypotheses"][sid.rsplit("-", 1)[1]]
        rows.append({"hypothesis": f"{spec['question']} {sid.rsplit('-', 1)[1]}: {hyp}", "strategy_id": sid, "spec_sha256": h,
                     "parameters": {"plan_sha256": h, "family": "Holm H1-H6", "thresholds": spec["signal"]["threshold"],
                                    "windows": spec["windows"],
                                    "pre_registration_reads": "outcome-blind only: ALIGN and CENSUS counts and feature terciles on discovery; "
                                                              "parity on consumed 2025 MNQ data (April 2025)"},
                     "instrument": "NQ prices, MNQ economics (signal: BATS:QQQ footprint)", "timeframe": "5m",
                     "status": "PREREGISTERED_BEFORE_DISCOVERY_RUN",
                     "partition": "discovery 2015-01-02..2018-12-31; validation 2019-01-02..2022-10-31 (opened only if discovery promotes H3)",
                     "timestamp": "2026-12-01T00:00:00+00:00", "source": "docs/research/qqq_support_flow/SPEC_v1.json"})
    if not a.apply:
        print(json.dumps(rows, indent=1))
        print(f"\nDRY RUN: {len(rows)} registrations, nothing written.")
        return 0
    for r in rows:
        if not REG.register_experiment(**r):
            raise SystemExit("not written")
    print("registered", len(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
