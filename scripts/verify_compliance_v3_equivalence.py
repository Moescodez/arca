#!/usr/bin/env python3
"""Read-only check that compliance v3 reproduces v2 on every saved development equity path.

Reads saved results under reports/futures/claude_research (mcp_v1 jobs and reachable_target_gate_v1 runs), runs
v2 `replay_account_risk` and v3 `replay_account_risk_v3`, and compares the receipts apart from `model_version`.
Writes nothing, registers nothing, opens no market data or holdout.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/verify_compliance_v3_equivalence.py
"""
from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.backtest.funded_account_compliance_v3 import replay_account_risk_v3  # noqa: E402

PATTERNS = ("reports/futures/claude_research/mcp_v1/*/*.json",
            "reports/futures/claude_research/reachable_target_gate_v1/runs/*/*.json")


def runs(obj):
    if isinstance(obj, dict):
        if "equity_ranges" in obj:
            yield obj
        for value in obj.values():
            yield from runs(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from runs(value)


def main() -> int:
    checked = differ = 0
    for pattern in PATTERNS:
        for path in sorted(glob.glob(str(ROOT / pattern))):
            for run in runs(json.loads(Path(path).read_text())):
                args = (run.get("equity_ranges"), run.get("sessions"), run.get("metrics"))
                v2 = {k: v for k, v in replay_account_risk(*args).items() if k != "model_version"}
                v3 = replay_account_risk_v3(*args, trade_count=len(run.get("trades") or []))
                same = v2 == {k: v for k, v in v3.items() if k != "model_version"}
                checked += 1
                differ += not same
                print(f"{'SAME' if same else 'DIFF'}  {v3['status']:15s} {Path(path).relative_to(ROOT)}")
    print(f"\n{checked} saved equity paths, {differ} differ")
    return 1 if differ or not checked else 0


if __name__ == "__main__":
    raise SystemExit(main())
