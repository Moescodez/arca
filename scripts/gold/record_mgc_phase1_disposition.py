#!/usr/bin/env python3
"""Seal MGC Phase 1 evidence and record its disposition, as scripts/record_study_disposition.py does
for the index-futures studies. Refuses unless verification passed. Never replaces an existing
DISPOSITION.json; registry events are idempotent.

    .venv/bin/python scripts/gold/record_mgc_phase1_disposition.py
"""
from __future__ import annotations

import glob
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_mgc_phase1_v1"
CONTENT = {
    "status": "NOT_PURSUED_INSUFFICIENT_SAMPLE",
    "conclusion": ("All 12 registered higher-timeframe presets, unchanged on MGC development data (240 sessions, 2025), are INSUFFICIENT_SAMPLE: "
                   "2 to 21 trades each, 126 in all. Signals are few (2 to 40) because the rules trade only 09:50 to 11:30 ET with the hourly trend aligned, "
                   "and the frozen $250 per-trade cap rejects many of them (20 of 33 OR_RETEST 5m signals). No P&L figure here supports or rejects an edge; "
                   "the best Holm-adjusted p is 1.0. Development result on MGC only, not XAUUSD, costs unconfirmed for the account."),
    "next_question": ("Does a gold-specific session hypothesis, written and registered before its development data is read, reach at least 30 trades "
                      "a year on MGC under the frozen $250 cap?"),
    "comparisons": ("Same rule family on MNQ development (IOC demonstration, TREND_PULLBACK 5m 2R): 13 trades in 179 sessions, so low counts are a property "
                    "of these rules, not of gold. MGC adds risk-cap rejections because opening-range stops on gold were wider than $250 for one contract."),
}


def main() -> int:
    verification = w.read(OUT / "verification.json")
    if verification.get("verified") is not True:
        raise SystemExit("⚠️ Verification did not pass; nothing recorded")
    checksums = OUT / "CHECKSUMS.json"
    if not checksums.exists():
        files = ["registration.json", "results.json", "verification.json"] + sorted(str(Path(p).relative_to(OUT)) for p in glob.glob(str(OUT / "runs/*/*.json")))
        checksums.write_text(json.dumps({f: w.sha(OUT / f) for f in files}, indent=2) + "\n")
    sealed = json.loads(checksums.read_text())
    if not all(w.sha(OUT / f) == d for f, d in sealed.items() if f != "DISPOSITION.json"):
        raise SystemExit("⚠️ Evidence no longer matches CHECKSUMS.json; nothing recorded")
    path = OUT / "DISPOSITION.json"
    if not path.exists():
        w.write(path, {**CONTENT, "market": "MGC", "not_xauusd": True, "verification_sha256": w.sha(OUT / "verification.json"),
                       "results_sha256": w.sha(OUT / "results.json"), "promotion_allowed": False, "independent_validation": "NOT_ESTABLISHED",
                       "broker_execution_enabled": False, "recorded_at": datetime.now(timezone.utc).isoformat()})
    saved, source_sha = w.read(path), w.sha(path)
    plan, rows = w.read(OUT / "registration.json"), registry.read_registry()
    added = 0
    for preset in plan["presets"]:
        outcome = next(e for e in rows if e["event_type"] == "experiment_outcome" and e.get("plan_sha256") == preset["plan_sha256"])
        added += registry.append_event({
            "event_id": hashlib.sha256(json.dumps(["disposition", outcome["event_id"]]).encode()).hexdigest(),
            "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"], "outcome_event_id": outcome["event_id"],
            "result_sha256": outcome["result_sha256"], "strategy_id": preset["config"]["id"], "spec_sha256": plan["spec_sha256"],
            "status": saved["status"], "next_question": saved["next_question"], "source": str(path.relative_to(ROOT)),
            "source_sha256": source_sha, "recorded_at": saved["recorded_at"], "broker_execution_enabled": False})
    sealed["DISPOSITION.json"] = source_sha
    checksums.write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ Disposition {saved['status']} recorded for {added} trials")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
