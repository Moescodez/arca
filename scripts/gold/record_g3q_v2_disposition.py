#!/usr/bin/env python3
"""Seal GOLD-G3-QUIET-SPEC-v2 evidence and record its disposition in the registry (append-only, once)."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import g3q_spec_v2 as spec  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_g3_quiet_v2"
NEXT = ("G3-QUIET is closed as specified. No window, cut, cost or rule is changed on this result, and 2024's positive year is not "
        "singled out. G3's own rules lost on unseen 2019-2024 data (-0.145R per trade under stress, 1,240 trades), so the G1-G6 session-"
        "breakout family has no supported edge. Any new gold hypothesis needs its own registered spec, its multiplicity counted, and "
        "data it has not been tuned on.")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    if json.loads((OUT / "verification.json").read_text()).get("verified") is not True:
        raise SystemExit("⚠️ Verification did not pass; nothing recorded")
    files = ["registration.json", "results.json", "trades.csv", "filter_log.json", "verification.json"]
    checks = OUT / "CHECKSUMS.json"
    if not checks.exists():
        checks.write_text(json.dumps({f: sha(OUT / f) for f in files}, indent=2) + "\n")
    sealed = json.loads(checks.read_text())
    if not all(sha(OUT / f) == d for f, d in sealed.items() if f != "DISPOSITION.json"):
        raise SystemExit("⚠️ Evidence no longer matches CHECKSUMS.json")
    res = json.loads((OUT / "results.json").read_text())
    path = OUT / "DISPOSITION.json"
    if not path.exists():
        path.write_text(json.dumps({"trial": spec.TRIAL, "status": res["part_A"]["verdict"], "part_B": res["part_B"]["classification"],
                                    "note": (f"Part A (GC proxy): {res['part_A']['primary']['n']} quiet-day trades, mean {res['part_A']['primary']['mean_r']:+.3f}R under stress, "
                                             f"95% CI {res['part_A']['primary']['ci95'][0]:+.3f} to {res['part_A']['primary']['ci95'][1]:+.3f}, p {res['part_A']['primary']['p_one_sided']:.3f}; "
                                             f"random-day p {res['part_A']['random_day_p']:.2f}; frozen account breached {res['part_A']['frozen_account']['breach']}. "
                                             f"Part B (MGC execution): {res['part_B']['executed']} trades, {res['part_B']['mean_r_stress']:+.3f}R under stress"),
                                    "next_question": NEXT, "promotion_allowed": False, "independent_validation": "FAILED_ON_UNSEEN_DATA",
                                    "results_sha256": sha(OUT / "results.json"), "verification_sha256": sha(OUT / "verification.json"),
                                    "broker_execution_enabled": False, "recorded_at": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n")
    saved, source_sha = json.loads(path.read_text()), sha(path)
    outcome = [e for e in registry.read_registry() if e["event_type"] == "experiment_outcome" and e.get("strategy_id") == spec.TRIAL]
    if len(outcome) != 1:
        raise SystemExit("⚠️ Expected exactly one outcome")
    o = outcome[0]
    added = registry.append_event({"event_id": hashlib.sha256(json.dumps(["disposition", o["event_id"]]).encode()).hexdigest(),
                                   "event_type": "experiment_disposition", "experiment_id": o["experiment_id"], "outcome_event_id": o["event_id"],
                                   "result_sha256": o["result_sha256"], "strategy_id": spec.TRIAL, "spec_sha256": spec.spec_sha256(), "status": saved["status"],
                                   "next_question": NEXT, "source": str(path.relative_to(ROOT)), "source_sha256": source_sha,
                                   "recorded_at": saved["recorded_at"], "broker_execution_enabled": False})
    sealed["DISPOSITION.json"] = source_sha
    checks.write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ Disposition {saved['status']} recorded ({added})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
