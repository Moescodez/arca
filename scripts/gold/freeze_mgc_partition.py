"""Freeze the MGC partition plan and cost model v1 in the registry, with hashes.

    .venv/bin/python scripts/gold/freeze_mgc_partition.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as events, specs  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_mgc_v1"


def main() -> int:
    events.require("research_decision", "GOLD-MGC-COVERAGE-PROBE-v1")
    plan = specs.partition_plan()
    plan_row = events.record("research_decision", specs.PARTITION_PLAN_NAME, {**plan, "plan_sha256": specs.plan_sha256()},
                             source="src/backtest/gold/specs.py")
    cost_row = events.record("research_decision", specs.COSTS["version"], {"instrument": "MGC", **specs.COSTS},
                             source="src/backtest/gold/specs.py")
    lane_row = events.record("research_decision", "GOLD-XAUUSD-VALIDATION-LANE-v0", {"instrument": "XAUUSD", **specs.XAUUSD_LANE},
                             source="src/backtest/gold/specs.py")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "partition_plan.json").write_text(json.dumps({"plan": plan, "plan_sha256": specs.plan_sha256(),
                                                         "registry_event": plan_row["event_checksum"],
                                                         "costs": specs.COSTS, "costs_event": cost_row["event_checksum"],
                                                         "xauusd_lane_event": lane_row["event_checksum"]}, indent=2) + "\n")
    print(json.dumps({"plan_sha256": specs.plan_sha256(), "plan_event": plan_row["event_checksum"][:16],
                      "costs_event": cost_row["event_checksum"][:16], "lane_event": lane_row["event_checksum"][:16]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
