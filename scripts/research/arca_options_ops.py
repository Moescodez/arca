"""ARCA OPTIONS operations (research only; no orders). Owner directive 2026-11-20.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/arca_options_ops.py status
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/arca_options_ops.py mark     # refuses outside mark time
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/arca_options_ops.py scan     # refuses unless the weekly scan is due

`mark` records both legs' bid/ask for every open idea 30 minutes before the regular close of the NYSE calendar bound by
the C1 forward protocol (12:30 ET on early closes such as 2026-11-27), applies the existing exit and outcome rules, and
appends to data/journal/arca_options_marks.jsonl. `scan` runs rules arca_options_scan_v2 (90+ days to expiration only)
on the week's first session from 10:30 ET and journals QUALIFIED/CONDITIONAL ideas. Module: src/research/arca_options_ops.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import arca_options_ops as O  # noqa: E402
from src.research import arca_options_scan as S  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["status", "mark", "scan"])
    args = ap.parse_args(argv)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    cal = O.load_calendar()
    if args.command == "status":
        print(json.dumps(O.status(now, cal), indent=1, default=str))
        return 0
    if args.command == "mark":
        due = O.mark_due(now, cal)
        if not due["due"]:
            print(json.dumps({"marked": 0, "skipped": due["reason"]}))
            return 0
        rows = O.mark_ideas(now, cal=cal)
        print(json.dumps({"marked": sum(r["event"] == "MARK" for r in rows), "outcomes": sum(r["event"] == "OUTCOME" for r in rows),
                          "session": due["session"], "mark_time_et": due["mark_time_et"], "marks_chain": S.verify_journal(O.MARKS)["status"]}))
        return 0
    due = O.scan_due(now, cal)
    if not due["due"]:
        print(json.dumps({"scanned": False, "skipped": due["reason"]}))
        return 0
    scan = S.run_scan(S.UNIVERSE, horizons=S.HORIZONS_V2, rules_version=S.RULES_VERSION_V2)
    path = S.write_scan(scan)
    journaled = S.journal_qualified(scan) if scan["market_session"] == "open" else []
    print(json.dumps({"scanned": True, "scan": str(path.relative_to(ROOT)), "verdicts": scan["verdict_counts"],
                      "journaled": len(journaled), "ideas_chain": S.verify_journal()["status"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
