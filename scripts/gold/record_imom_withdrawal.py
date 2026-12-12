#!/usr/bin/env python3
"""Record TF-GOLD-IMOM-SETTLE-v1 as WITHDRAWN_UNRUN (ECONOMIC_NO_GO) and append two corrections. Reads no bars.

Owner, 2026-11-06: "Decision: APPROVED — withdraw TF-GOLD-IMOM-SETTLE-v1 without execution." Append-only: the spec
decision, the registration and the runner amendment stay exactly as recorded. Idempotent; refuses if the trial has any
result or outcome. Seals reports/futures/claude_research/gold_imom_v1/ with CHECKSUMS.json.

    .venv/bin/python scripts/gold/record_imom_withdrawal.py
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import imom_spec as spec, registry_events as events  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_imom_v1"
AUDIT_DOC, AUDIT_COMMIT = "docs/xauusd/IMOM_PRE_RUN_ECONOMIC_AUDIT.md", "2d1a565"
AMENDMENT = "TF-GOLD-IMOM-SETTLE-v1-RUNNER-AMENDMENT-1"
APPROVAL = "owner, 2026-11-06 ('Decision: APPROVED — withdraw TF-GOLD-IMOM-SETTLE-v1 without execution.')"
CORRECTION_APPROVAL = "owner, 2026-11-06 ('Append corrections for the understated expected gross economics and the unsupported approval wording')"
SOURCE = "scripts/gold/record_imom_withdrawal.py"


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    rows = registry.read_registry()                      # raises if the checksum chain is broken
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == spec.TRIAL]
    if len(regs) != 1:
        raise SystemExit("⚠️ Expected exactly one registration")
    if (OUT / "results.json").exists() or any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == spec.TRIAL for r in rows):
        raise SystemExit("⚠️ The trial has a result or outcome; it cannot be withdrawn unrun")
    amendment = events.require("research_decision", AMENDMENT)["payload"]
    decision = events.require("research_decision", spec.NAME)
    audit_bytes = subprocess.run(["git", "show", f"{AUDIT_COMMIT}:{AUDIT_DOC}"], cwd=ROOT, capture_output=True, check=True).stdout
    if audit_bytes != (ROOT / AUDIT_DOC).read_bytes():
        raise SystemExit("⚠️ The audit document differs from commit 2d1a565")
    audit = {"document": AUDIT_DOC, "commit": AUDIT_COMMIT, "sha256": sha_bytes(audit_bytes)}
    plan_sha = regs[0]["parameters"]["plan_sha256"]

    withdrawal = {
        "trial": spec.TRIAL, "spec": spec.NAME, "state": "WITHDRAWN_UNRUN", "reason": "ECONOMIC_NO_GO",
        "detail": "Pre-run audit: the paper's GC slope is 0.0109 (Table B3 slopes are x100), so the expected gross is beta x E|r_ROD|, "
                  "about $1.6 per MGC contract per trade over Stage P ($0.95-$2.43 across scenarios), against $3.92 base and $6.50 "
                  "stress round-trip costs. Break-even needs 1.6-4.1 times the paper's beta at base; passing the registered test about 5 times",
        "audit": audit, "registration_plan_sha256": plan_sha, "registration_event_id": regs[0]["event_id"],
        "never_run": "No bar, signal, trade or return was computed: no results.json and no experiment_outcome for the trial",
        "counted": "The registration stays in the registry and counts as a trial",
        "preserved": "The spec decision, the registration and the runner amendment rows are unchanged; nothing is deleted",
        "approved": APPROVAL,
    }
    economics = {
        "corrects": f"research_decision {spec.NAME} (event {decision['event_id']}): SOURCE.gold_estimates quoted 'beta_ROD 1.09'; "
                    "SPEC.economics_before_data.break_even_rho, expected_gross_per_contract and prior_expectation",
        "correction": "Table B3 states 'slope coefficients are multiplied by 100': GC beta_ROD = 0.0109 (t 2.95, 95% interval 0.0037-0.0181). "
                      "Paper-implied gross = beta x E|r_ROD| = $0.95-$2.43 per contract per trade for 0.8-1.2% daily volatility at "
                      "2019-2024 prices, about $1.6 over Stage P; not $0.28-$1.67. 'Below the $1.92 fee alone in every scenario' is "
                      "false in 3 of 15 cells; gross stays below the $3.92 base cost in all 15. At the upper 95% bound it is $1.58-$4.05, "
                      "never above $6.50",
        "rules_affected": "None. The rule uses only the sign of r_ROD; the rho figures came from R2 and are unaffected",
        "audit": audit, "approved": CORRECTION_APPROVAL,
    }
    wording = {
        "corrects": f"research_decision {AMENDMENT}, payload field 'approved'",
        "original_text": amendment["approved"],
        "correction": "Only the registration was approved by the owner. Claude recorded the amendment without a separate owner approval, "
                      "and 'needs no new trial' was Claude's judgement. The amendment was never ratified and never used: the trial is "
                      "withdrawn unrun",
        "audit": audit, "approved": CORRECTION_APPROVAL,
    }
    names = {"withdrawal": f"{spec.TRIAL}-WITHDRAWN-1", "economics": f"{spec.NAME}-ECONOMICS-CORRECTION-1", "wording": f"{AMENDMENT}-WORDING-CORRECTION-1"}
    recorded = {k: events.record("research_decision", names[k], p, source=SOURCE)
                for k, p in (("withdrawal", withdrawal), ("economics", economics), ("wording", wording))}
    record = {"names": names, "events": {k: {"event_id": v["event_id"], "payload_sha256": v["payload_sha256"]} for k, v in recorded.items()},
              "payloads": {"withdrawal": withdrawal, "economics": economics, "wording": wording}}
    (OUT / "withdrawal.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    files = sorted(p.name for p in OUT.iterdir() if p.is_file() and p.name != "CHECKSUMS.json")
    (OUT / "CHECKSUMS.json").write_text(json.dumps({f: sha_bytes((OUT / f).read_bytes()) for f in files}, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"recorded": names, "sealed": files}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
