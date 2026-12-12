#!/usr/bin/env python3
"""Apply the R-1 reconciliation (owner 2026-11-20: "approve the R-1 closure writer and recommendations 1-4").

    .venv/bin/python scripts/research/apply_r1_closures.py --dry-run     # on a registry copy
    .venv/bin/python scripts/research/apply_r1_closures.py --approved    # real, append-only

Input: reports/research/reconciliation_2026-11-20/DRY_RUN_CLASSIFICATION.json (289 open registrations, classified read-only).
Owner recommendations applied: (1) the 13 opening-range v1_3 rows are withdrawn unrun; (2) the 120 equity-universe rows are
withdrawn unrun; (3) TF-MNQ-C1-INDEPENDENT-01 stays open; (4) TF-NATIVE-HTF-MNQ-TREND_PULLBACK-15-2R-repair6 is withdrawn unrun.
ACTIVE_KEEP_OPEN rows are not touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research import registry_closures as RC  # noqa: E402

SRC = ROOT / "reports/research/reconciliation_2026-11-20/DRY_RUN_CLASSIFICATION.json"
APPROVAL = "approve the R-1 closure writer and recommendations 1-4 (owner, 2026-11-20)"
RECORDED_AT = "2026-11-20"


def prepared() -> tuple[list[dict], set[str], dict]:
    raw = json.loads(SRC.read_text())
    items = raw if isinstance(raw, list) else raw["items"]
    keep = {i["experiment_id"] for i in items if i["class"] == "ACTIVE_KEEP_OPEN"}
    out = []
    for i in items:
        if i["class"] == "UNCERTAIN":
            if i["strategy_id"] != "TF-NATIVE-HTF-MNQ-TREND_PULLBACK-15-2R-repair6":
                raise SystemExit(f"refused: unexpected uncertain item {i['strategy_id']}")
            i = {**i, "class": "NOT_RUN_WITHDRAWN", "proposed_event": {
                "event_type": "experiment_disposition", "status": "WITHDRAWN_UNRUN", "not_run_reason": "OWNER_WITHDRAWN",
                "source_reason": "never compiled or run (native_session_v1/PROTOCOL.json); owner 2026-11-20 recommendation 4: parity run no longer wanted"}}
        if i["class"] != "ACTIVE_KEEP_OPEN":
            out.append(i)
    # recommendations 1-3 are what the classification already says; refuse if it does not
    v13 = [i for i in out if i["strategy_id"].startswith("tv-orb15-") and i["strategy_id"].endswith("_3")]
    eq = [i for i in out if i["strategy_id"].startswith(("U0_", "U1_", "U2_"))]
    c1 = [i for i in items if i["strategy_id"] == "TF-MNQ-C1-INDEPENDENT-01"]
    checks = {"v1_3_withdrawn": len(v13) == 13 and all(i["proposed_event"]["status"] == "WITHDRAWN_UNRUN" for i in v13),
              "equity_withdrawn": len(eq) == 120 and all(i["proposed_event"]["status"] == "WITHDRAWN_UNRUN" for i in eq),
              "c1_01_kept_open": len(c1) == 1 and c1[0]["experiment_id"] in keep}
    if not all(checks.values()):
        raise SystemExit(f"refused: classification does not match recommendations 1-3: {checks}")
    return out, keep, checks


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--approved", action="store_true")
    a = ap.parse_args()
    items, keep, checks = prepared()
    source = f"scripts/research/apply_r1_closures.py; classification sha256 {hashlib.sha256(SRC.read_bytes()).hexdigest()}"
    old = registry.PATH
    if a.dry_run:
        tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
        shutil.copy2(old, tmp)
        registry.PATH = tmp
    try:
        rows = registry.read_registry()
        events = RC.plan(items, rows, keep_open=keep, approval=APPROVAL, recorded_at=RECORDED_AT, source=source)
        res = RC.write(events)
        after = RC.open_registrations(registry.read_registry())
    finally:
        registry.PATH = old
    print(json.dumps({"mode": "DRY RUN (copy)" if a.dry_run else "WRITTEN", "checks": checks, **res,
                      "by_type_status": Counter(f"{e['event_type']}:{e['status']}" for e in events).most_common(),
                      "open_after": len(after), "kept_open": len(keep)}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
