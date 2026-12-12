#!/usr/bin/env python3
"""Claude's review records for the bot-run VOLMAN study (no TradingView access; reads only Arca's own files).

    .venv/bin/python scripts/research/volman_v2_review.py probe-ok FIRST_DAY NOTES   # after reading the probe screenshots
    .venv/bin/python scripts/research/volman_v2_review.py attempts-reviewed NOTES    # owner's answer about earlier attempts
    .venv/bin/python scripts/research/volman_v2_review.py study-ok NOTES             # after reading all 8 study screenshots

probe-ok binds the review to the workflow code that will run the study (tradingview_workflow.code_bindings()); the launcher
refuses the study if that code changed or if the chart's first trading day is later than the census first bar (1997-09-09).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports/research/volman_v2"
CENSUS_FIRST = 19970909


def bindings_sha() -> str:
    from src.research import tradingview_workflow as wf
    return hashlib.sha256(json.dumps(wf.code_bindings(), sort_keys=True).encode()).hexdigest()


def now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "probe-ok":
        first = int(argv[2])
        if first > CENSUS_FIRST:
            raise SystemExit(f"refused: chart history starts {first}, later than the census first bar {CENSUS_FIRST}")
        run = json.loads((OUT / "UIPROBE_RUN.json").read_text())
        rec = {"verified_at": now(), "probe_job": run["job"], "first_day": first, "notes": " ".join(argv[3:]),
               "workflow_bindings_sha256": bindings_sha()}
        (OUT / "UIPROBE_VERIFIED.json").write_text(json.dumps(rec, indent=1))
    elif cmd == "attempts-reviewed":
        folders = sorted(p.name for p in OUT.glob("screens_*")) + sorted(p.name for p in OUT.glob("study_*"))
        rec = {"reviewed_at": now(), "covers": folders, "notes": " ".join(argv[2:])}
        (OUT / "ATTEMPTS_REVIEWED.json").write_text(json.dumps(rec, indent=1))
    elif cmd == "study-ok":
        pending = json.loads((OUT / "CAPTURED_PENDING_REVIEW.json").read_text())
        rec = {**pending, "awaiting_review": False, "content_verified_at": now(), "notes": " ".join(argv[2:])}
        (OUT / "STUDY_RECEIPT.json").write_text(json.dumps(rec, indent=1))
    elif cmd == "check-bindings":
        rec = json.loads((OUT / "UIPROBE_VERIFIED.json").read_text())
        ok = rec.get("workflow_bindings_sha256") == bindings_sha() and int(rec.get("first_day", 99999999)) <= CENSUS_FIRST
        print("probe review valid for the current workflow code" if ok else "probe review does NOT match the current workflow code")
        return 0 if ok else 1
    else:
        print(__doc__)
        return 2
    print("recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
