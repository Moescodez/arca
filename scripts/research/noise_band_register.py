"""Register the five NOISEBAND-NQ-v1 trials (REGISTERED_BEFORE_BARS). Append-only.

    .venv/bin/python scripts/research/noise_band_register.py            # dry run: prints the exact entries, writes nothing
    .venv/bin/python scripts/research/noise_band_register.py --apply    # writes (owner approved the shown entries)

The script refuses to write when:
- the spec hash differs from SPEC_v1.sha256;
- any trial ID is already registered;
- RESULT.json exists.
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

SPEC = ROOT / "docs/research/noise_band/SPEC_v1.json"
TIMESTAMP = "2026-11-25T00:00:00+00:00"
PARTITIONS = {
    "T1": "development, post-publication: NQ 2024-11-01..2026-01-01 (consumed by other rules; never this one); 2026 sealed and excluded",
    "T2": "development, post-publication: NQ 2024-11-01..2026-01-01 (diagnostic only)",
    "T3": "development, pre-publication replication: NQ 2010-06-07..2014-12-31 (2010-06-07..2011-11-18 fresh; rest seen at 5 min on TradingView)",
    "T4": "development, pre-publication replication: NQ 2019-05-06..2022-10-21 (consumed)",
    "C1": "descriptive: T3 + T4 trades",
}


def entries() -> list[dict]:
    spec_sha = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if spec_sha != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    spec = json.loads(SPEC.read_text())
    out = []
    for t in spec["trials"]:
        out.append({"hypothesis": f"{spec['question']} Trial {t['id']}: {t['role']}.",
                    "strategy_id": t["registry_strategy_id"], "spec_sha256": spec_sha,
                    "parameters": {"trial": t["id"], "window": t.get("window"), "variant": t.get("variant"),
                                   "execution_model": spec["execution"]["model"], "family_trials": 5,
                                   "benchmark_draws": spec["benchmark"]["draws"], "plan_sha256": spec_sha,
                                   "pre_registration_reads": "admission and loader structure only (session, row, roll and "
                                                             "missing-minute counts; column schemas); no price summary, "
                                                             "signal or outcome computed"},
                    "instrument": "MNQ (NQ bars)", "timeframe": "1m", "partition": PARTITIONS[t["id"]],
                    "status": "REGISTERED_BEFORE_BARS", "timestamp": TIMESTAMP,
                    "source": "docs/research/noise_band/SPEC_v1.json"})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    rows = entries()
    existing = {r.get("strategy_id") for r in REG.read_registry()}
    clash = [e["strategy_id"] for e in rows if e["strategy_id"] in existing]
    if clash:
        raise SystemExit(f"already registered: {clash}")
    if (ROOT / "reports/research/noise_band_v1/RESULT.json").exists():
        raise SystemExit("RESULT.json exists")
    if not args.apply:
        print(json.dumps(rows, indent=1))
        print(f"DRY RUN: {len(rows)} entries, nothing written")
        return 0
    for e in rows:
        if not REG.register_experiment(**e):
            raise SystemExit(f"not written (duplicate event): {e['strategy_id']}")
    print(f"written: {[e['strategy_id'] for e in rows]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
