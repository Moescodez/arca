#!/usr/bin/env python3
"""Health gate for the unattended MNQ-C1 forward paper run. Read-only except for its own two outputs.

    .venv/bin/python scripts/paper/health_c1.py            # check, write HEALTH.json, append HEALTH_LOG.jsonl
    .venv/bin/python scripts/paper/health_c1.py --no-write # check and print only

Exit 0: the daily run may start (WARNs are reported). Exit 3: a blocking check failed (disk, protocol, a running
collector, a broken journal chain, or a check that could not run), so the run must not start. Any other exit code,
including a crash of this script, also means do not run: the wrapper treats only 0 as permission.
Prints no secrets: the collector's state is read by named fields only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.paper_execution import health  # noqa: E402

OUT = ROOT / "reports/paper/forward"


def write(result: dict, out: Path | None = None) -> None:
    out = out or OUT
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / ".HEALTH.json.tmp"
    tmp.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, out / "HEALTH.json")
    with open(out / "HEALTH_LOG.jsonl", "a") as log:
        log.write(json.dumps({"checked_at": result["checked_at"], "overall": result["overall"],
                              "run_allowed": result["run_allowed"], "blocked_by": result["blocked_by"],
                              "not_ok": [f"{i['level']}:{i['check']}" for i in result["items"] if i["level"] != "OK"]},
                             sort_keys=True) + "\n")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--no-agents", action="store_true", help="skip the launchd query (e.g. inside a sandbox)")
    a = p.parse_args()
    result = health.check(include_agents=not a.no_agents)
    if not a.no_write:
        write(result)
    for i in result["items"]:
        print(f"{i['level']:4}  {i['check']:<34} {i['detail']}")
    print(f"overall {result['overall']}; run {'allowed' if result['run_allowed'] else 'BLOCKED by ' + ', '.join(result['blocked_by'])}")
    print(result["mode"])
    return 0 if result["run_allowed"] else 3


if __name__ == "__main__":
    sys.exit(main())
