#!/usr/bin/env python3
"""Seal gold_sessions_v1 and record one disposition per hypothesis. Refuses unless verification passed.

    .venv/bin/python scripts/gold/record_gold_sessions_disposition.py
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

from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_sessions_v1"
NEXT = ("For G1 only: does a same-direction random-entry benchmark, in the same London windows and sessions, show the breakout "
        "timing beats random entries? Then, with owner approval, one preregistered validation run on 2026-H1.")
NOTES = {
    "G1": ("Meets the frozen FURTHER_TESTING_JUSTIFIED thresholds (83 trades, net +805.24, stress +410.50, 11 active months), but the "
           "evidence is weak: sign-flip p 0.62, Holm 1.0, daily-net 95% CI [-9.69, 16.93], expectancy 0.021R, max closed drawdown 1,597.84. "
           "A development result on MGC only. Permits only the random-entry benchmark and a validation proposal."),
    "G2": "INSUFFICIENT_SAMPLE: 24 trades. Net without the best trade is negative.",
    "G3": ("FAILED_ECONOMIC_HYPOTHESIS: net +9.92 on 96 trades, negative without the best trade, stress -697. The frozen research account "
           "breached on 2025-07-18, so 107 later signals were refused."),
    "G4": "INSUFFICIENT_SAMPLE: 26 trades, net negative; 55 signals skipped by the $250 cap (0.5 ATR stops).",
    "G5": "INSUFFICIENT_SAMPLE: 21 trades; NR7 days are rare by construction.",
    "G6": "INSUFFICIENT_SAMPLE: 14 trades.",
}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    if json.loads((OUT / "verification.json").read_text()).get("verified") is not True:
        raise SystemExit("⚠️ Verification did not pass; nothing recorded")
    checks = OUT / "CHECKSUMS.json"
    if not checks.exists():
        files = ["registration.json", "results.json", "verification.json"] + sorted(str(Path(p).relative_to(OUT)) for p in glob.glob(str(OUT / "runs/*/*.json")))
        checks.write_text(json.dumps({f: sha(OUT / f) for f in files}, indent=2) + "\n")
    sealed = json.loads(checks.read_text())
    if not all(sha(OUT / f) == d for f, d in sealed.items() if f != "DISPOSITION.json"):
        raise SystemExit("⚠️ Evidence no longer matches CHECKSUMS.json")
    results = json.loads((OUT / "results.json").read_text())
    path = OUT / "DISPOSITION.json"
    if not path.exists():
        path.write_text(json.dumps({"market": "MGC", "not_xauusd": True, "per_hypothesis": {c["hypothesis"]: {"status": c["disposition"], "note": NOTES[c["hypothesis"]]}
                                                                                         for c in results["cards"]},
                                    "next_question": NEXT, "promotion_allowed": False, "independent_validation": "NOT_ESTABLISHED",
                                    "verification_sha256": sha(OUT / "verification.json"), "results_sha256": sha(OUT / "results.json"),
                                    "broker_execution_enabled": False, "recorded_at": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n")
    saved, source_sha = json.loads(path.read_text()), sha(path)
    plan, rows = json.loads((OUT / "registration.json").read_text()), registry.read_registry()
    added = 0
    for t in plan["trials"]:
        outcome = next(e for e in rows if e["event_type"] == "experiment_outcome" and e.get("plan_sha256") == t["plan_sha256"])
        status = saved["per_hypothesis"][t["hypothesis"]]["status"]
        added += registry.append_event({
            "event_id": hashlib.sha256(json.dumps(["disposition", outcome["event_id"]]).encode()).hexdigest(),
            "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"], "outcome_event_id": outcome["event_id"],
            "result_sha256": outcome["result_sha256"], "strategy_id": t["id"], "spec_sha256": plan["spec_sha256"], "status": status,
            "next_question": NEXT if t["hypothesis"] == "G1" else "Closed as specified; no parameter is tuned on this result.",
            "source": str(path.relative_to(ROOT)), "source_sha256": source_sha, "recorded_at": saved["recorded_at"], "broker_execution_enabled": False})
    sealed["DISPOSITION.json"] = source_sha
    checks.write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ {added} dispositions recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
