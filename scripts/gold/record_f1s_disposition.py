#!/usr/bin/env python3
"""Seal GOLD-F1S-EXITS Stage D evidence and record its disposition in the registry (append-only, once)."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import f1s_spec as spec  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_f1s_exits_v1"
NOTE = ("Pre-registered gate failed on drawdown: mean paired dR +0.004 (base) and +0.006 (stress) over 220 paired sessions, both > 0, "
        "but V's ledger drawdown 19.37R exceeds O's 18.20R. Primary p = 0.47, 95% CI [-0.112, +0.117]: no detectable difference. "
        "In-sample for F1. The frozen-account gap (O breached 2025-07-18 at +$9.92 on 96 trades; V survived at +$5,667.76 on 232) is path "
        "dependence, not per-trade edge: per-trade R is the same in the ledger.")
NEXT = ("Closed as specified. No k, formula or tercile variant is tried on this result; Stage C is not registered. "
        "Any forecast-informed rule needs a new versioned spec, fixed before data F1 has not seen.")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    if json.loads((OUT / "verification_stage_d.json").read_text()).get("verified") is not True:
        raise SystemExit("⚠️ Verification did not pass; nothing recorded")
    files = ["registration.json", "results_stage_d.json", "trades_stage_d.csv", "verification_stage_d.json"]
    checks = OUT / "CHECKSUMS.json"
    if not checks.exists():
        checks.write_text(json.dumps({f: sha(OUT / f) for f in files}, indent=2) + "\n")
    sealed = json.loads(checks.read_text())
    if not all(sha(OUT / f) == d for f, d in sealed.items() if f != "DISPOSITION.json"):
        raise SystemExit("⚠️ Evidence no longer matches CHECKSUMS.json")
    res = json.loads((OUT / "results_stage_d.json").read_text())
    status = "CLOSED_NO_IMPROVEMENT" if res["gate"] == "CLOSED_NO_IMPROVEMENT" else res["gate"]
    path = OUT / "DISPOSITION.json"
    if not path.exists():
        path.write_text(json.dumps({"market": "MGC", "not_xauusd": True, "trial": spec.TRIAL_D, "status": status, "note": NOTE, "next_question": NEXT,
                                    "promotion_allowed": False, "independent_validation": "NOT_ESTABLISHED", "stage_c_registered": False,
                                    "results_sha256": sha(OUT / "results_stage_d.json"), "verification_sha256": sha(OUT / "verification_stage_d.json"),
                                    "broker_execution_enabled": False, "recorded_at": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n")
    saved, source_sha = json.loads(path.read_text()), sha(path)
    rows = registry.read_registry()
    outcome = [e for e in rows if e["event_type"] == "experiment_outcome" and e.get("strategy_id") == spec.TRIAL_D]
    if len(outcome) != 1:
        raise SystemExit("⚠️ Expected exactly one Stage D outcome")
    o = outcome[0]
    added = registry.append_event({
        "event_id": hashlib.sha256(json.dumps(["disposition", o["event_id"]]).encode()).hexdigest(),
        "event_type": "experiment_disposition", "experiment_id": o["experiment_id"], "outcome_event_id": o["event_id"],
        "result_sha256": o["result_sha256"], "strategy_id": spec.TRIAL_D, "spec_sha256": spec.spec_sha256(), "status": saved["status"],
        "next_question": NEXT, "source": str(path.relative_to(ROOT)), "source_sha256": source_sha, "recorded_at": saved["recorded_at"],
        "broker_execution_enabled": False})
    sealed["DISPOSITION.json"] = source_sha
    checks.write_text(json.dumps(sealed, indent=2) + "\n")
    print(f"✅ Disposition {saved['status']} recorded ({added} event)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
