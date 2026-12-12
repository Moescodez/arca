"""Register QQQ-INDICATORS-MTF-v1: 14 part B registrations (rule x side, each covering its timeframes) + 1 part A."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import experiment_registry as REG  # noqa: E402

SPEC = ROOT / "docs/research/qqq_indicators_mtf/SPEC_v1.json"


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true"); a = ap.parse_args(argv)
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    have = {r.get("strategy_id") for r in REG.read_registry()}
    rows = []
    for sid in spec["registry_ids"]:
        if sid in have:
            raise SystemExit(f"already registered: {sid}")
        part_a = sid.endswith("PART-A")
        rows.append({"hypothesis": spec["question"] + (" Part A: descriptive indicator filters on phase-1 pattern trades." if part_a else f" Part B rule {sid.split('v1-')[1]}."),
                     "strategy_id": sid, "spec_sha256": h, "parameters": {"plan_sha256": h, "timeframes": spec["timeframes"],
                     "pre_registration_reads": "QQQ bars previously read by phase 1 (patterns); no indicator signal or outcome computed"},
                     "instrument": "QQQ", "timeframe": "multi", "status": "REGISTERED_BEFORE_BARS" if not part_a else "REGISTERED_DESCRIPTIVE",
                     "partition": "exploration: QQQ 2024-11-04..2026-11-26 (consumed by phase 1 for patterns; 2026 under owner release)",
                     "timestamp": "2026-11-29T00:00:00+00:00", "source": "docs/research/qqq_indicators_mtf/SPEC_v1.json"})
    if not a.apply:
        print(json.dumps([r["strategy_id"] for r in rows], indent=1)); return 0
    for r in rows:
        if not REG.register_experiment(**r):
            raise SystemExit(f"not written {r['strategy_id']}")
    print("written", len(rows)); return 0


if __name__ == "__main__":
    raise SystemExit(main())
