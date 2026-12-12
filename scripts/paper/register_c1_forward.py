#!/usr/bin/env python3
"""Register the six MNQ-C1 forward paper trials. PREVIEW by default: prints the exact rows and writes nothing.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/register_c1_forward.py --calendar CAL.json            # preview
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/register_c1_forward.py --calendar CAL.json --approved "owner text"

With --approved (the owner's words), it:
  1. writes an approved copy of the calendar (status OWNER_APPROVED, with the approval text) if it was a draft;
  2. appends six experiment_registration rows through the guarded, hash-chained registry: one per trial, all with the
     same timestamp, the protocol's sha256 as spec, and the calendar's sha256, feed, seed and verdict rule;
  3. prints the exact `forward_c1.py --init` command that writes the protocol.
Refuses if any of the six is already registered, if the protocol's pinned sources no longer match, or if the
calendar lacks a collected session. Registering is the evaluation boundary: only sessions collected afterwards count.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forward_eod import forward_sessions  # noqa: E402

from src.paper_execution import forward  # noqa: E402
from src.research.experiment_registry import read_registry, register_experiment  # noqa: E402

PROTOCOL = ROOT / "docs/research/c1_forward/FORWARD_PROTOCOL.json"
SEED = 20261110


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--calendar", required=True)
    p.add_argument("--approved")
    a = p.parse_args()
    spec = json.loads(PROTOCOL.read_text())
    changed = [s for s, h in spec["sources_sha256"].items() if sha(ROOT / s) != h]
    if changed:
        raise SystemExit(f"refused: pinned sources changed since the protocol was written: {changed}")
    if spec.get("feed_product") != "NQ" or spec.get("feed_decision", {}).get("choice") != "NQ bars now":
        raise SystemExit("refused: the protocol does not record the owner's feed decision")
    existing = {r["strategy_id"] for r in read_registry() if r.get("event_type") == "experiment_registration"}
    already = sorted(set(forward.TRIALS) & existing)
    if already:
        raise SystemExit(f"refused: already registered: {already}")
    calendar_path = ROOT / a.calendar
    calendar = json.loads(calendar_path.read_text())
    collected = {s["session"] for s in forward_sessions("NQ")}
    missing = sorted(collected - set(calendar["scheduled_sessions"]))
    if missing:
        raise SystemExit(f"refused: calendar lacks collected sessions {missing}")
    now = datetime.now(timezone.utc).isoformat()
    approved_calendar = calendar_path
    if a.approved and str(calendar.get("status", "")).startswith("DRAFT"):
        approved_calendar = calendar_path.with_name(calendar_path.name.replace("_draft_", "_approved_"))
        if approved_calendar.exists():
            raise SystemExit(f"refused: {approved_calendar} exists")
        approved_calendar.write_text(json.dumps({**calendar, "status": "OWNER_APPROVED",
                                                 "approval": {"text": a.approved, "at": now}}, indent=2) + "\n")
    calendar_sha = sha(approved_calendar)
    rows = []
    for trial, (run, reward) in forward.TRIALS.items():
        role = spec["trials"][trial]["role"]
        rows.append(dict(
            hypothesis=("MNQ-C1 (frozen rule and decision policy, resting-limit v2, research costs) on forward NQ bars "
                        f"has positive mean net R per trade; this trial is the {role} arm ({reward}R, "
                        f"{forward.RUNS[run]['slip']} tick). Verdict by forward_stats: SUPPORTED_EDGE, "
                        "NO_SUPPORTED_EDGE or INSUFFICIENT_EVIDENCE at 250 primary trades or 24 months."),
            strategy_id=trial, spec_sha256=sha(PROTOCOL),
            parameters={"group": forward.GROUP, "run": run, "reward": str(reward), "slippage_ticks": forward.RUNS[run]["slip"],
                        "role": role, "feed_product": "NQ", "economics": "MNQ", "control_seed": SEED,
                        "calendar_file": str(approved_calendar.relative_to(ROOT)), "calendar_sha256": calendar_sha,
                        "protocol_file": str(PROTOCOL.relative_to(ROOT)), "warmup_sessions": forward.WARMUP_SESSIONS,
                        "evaluation": spec["evaluation"]["support_rule"]},
            instrument="MNQ (NQ bars)", timeframe="5m signals, 1m resting-limit v2 execution, 09:30-16:00 ET",
            partition="prospective_forward_after_registration", status="REGISTERED_PROSPECTIVE", timestamp=now,
            source="docs/research/c1_forward/FORWARD_PROTOCOL.json"))
    print(json.dumps({"mode": "WRITE" if a.approved else "PREVIEW (nothing written)", "timestamp": now,
                      "protocol_sha256": sha(PROTOCOL), "calendar": str(approved_calendar.relative_to(ROOT)),
                      "calendar_sha256": calendar_sha, "control_seed": SEED,
                      "rows": [{k: r[k] for k in ("strategy_id", "status", "partition")} | {"role": r["parameters"]["role"]}
                               for r in rows]}, indent=2))
    if not a.approved:
        return 0
    for r in rows:
        if not register_experiment(**r):
            raise SystemExit(f"refused by the registry: {r['strategy_id']}")
    print("\nRegistered. Next, write the protocol once:\n"
          f'OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/forward_c1.py --init --product NQ '
          f'--calendar {approved_calendar.relative_to(ROOT)} --seed {SEED} --approved "{a.approved}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
