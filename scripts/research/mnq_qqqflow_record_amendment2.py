"""Append one research_decision recording MNQ-QQQFLOW-SUPPORT-v1 Amendment 2 (owner approval 2026-12-01).

Amendment 2 is a code relocation made after registration and before any outcome. It links the registered spec sha
(4c63dd7d...) to the re-pinned spec for H1-H6 and adds no trial. The script refuses if the spec or any pinned file
differs from what the amendment states, or if any QQQFLOW analysis result already exists.

    .venv/bin/python scripts/research/mnq_qqqflow_record_amendment2.py            # dry run: print the event
    .venv/bin/python scripts/research/mnq_qqqflow_record_amendment2.py --append   # append it once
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

from src.research.experiment_registry import append_event, read_registry  # noqa: E402

NAME = "MNQ-QQQFLOW-SUPPORT-v1-AMENDMENT-2"
D = ROOT / "docs/research/qqq_support_flow"
SPEC = D / "SPEC_v1.json"
OUT = ROOT / "reports/research/mnq_qqqflow_support_v1"
OLD_SPEC = "4c63dd7d4d1ff6a5cdae7f80a864e7fdaa5cef90c5e3ceb521628b57f1608f09"
EXPECTED = {
    "src/paper_execution/account_sim.py": "fde09741fba4a956535d8bdc0ba1e8c6d08fb78e628b78be16e21ef9bd1596b5",
    "src/research/mnq_qqqflow_funded.py": "f83c889a5a2251771ac824c6c7736bd750a97e35c457b4e328c22a114a338611",
    "src/research/mnq_qqqflow_analysis.py": "54a678fed77680e9687cca743e61c6d5a02057d7ac602b399b4b20f311e1b479",
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--append", action="store_true")
    a = p.parse_args()
    spec = json.loads(SPEC.read_text())
    new_spec = sha(SPEC)
    if new_spec != (D / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("refused: SPEC_v1.sha256 does not match SPEC_v1.json")
    for rel, digest in EXPECTED.items():
        if spec["engine"]["code_sha256"].get(rel) != digest or sha(ROOT / rel) != digest:
            raise SystemExit(f"refused: {rel} differs from Amendment 2")
    results = sorted(str(x.relative_to(ROOT)) for x in OUT.rglob("RESULT.json")) if OUT.exists() else []
    if results:
        raise SystemExit(f"refused: an outcome exists {results}")
    regs = {r.get("strategy_id"): r.get("spec_sha256") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    trials = spec["registry_ids"]
    if any(regs.get(t) != OLD_SPEC for t in trials):
        raise SystemExit("refused: the registered trials do not all carry the replaced spec sha")
    event = {
        "event_id": hashlib.sha256(NAME.encode()).hexdigest(), "event_type": "research_decision", "name": NAME,
        "strategy_id": spec["id"], "recorded_at": datetime.now(timezone.utc).isoformat(),
        "status": "SPEC_AMENDED_CODE_RELOCATION",
        "approval": "owner 2026-12-01: 'approve QQQFLOW Amendment 2'",
        "applies_to_trials": trials, "replaces_spec_sha256": OLD_SPEC, "spec_sha256": new_spec,
        "changes": {"code_sha256": EXPECTED,
                    "summary": "lifecycle(risk_fraction_den) moved verbatim out of the MNQ-C1-pinned account_sim.py; "
                               "analysis imports it from mnq_qqqflow_funded"},
        "unchanged": ["hypotheses H1-H6 and Holm family", "cuts", "windows", "gates", "funded grid", "resampling",
                      "account choice", "trial count (6)"],
        "outcome_blind": "no discovery or validation RESULT.json exists; no R, P&L or hypothesis figure computed",
        "verification": ["identical to the 7d21ae2e lifecycle on 240 grid cells",
                         "tests/test_mnq_qqqflow_funded.py and tests/test_account_sim.py pass"],
        "not_a_trial_registration": True, "rerun": False,
        "source": str((D / "AMENDMENT_2_DRAFT.md").relative_to(ROOT)), "source_sha256": sha(D / "AMENDMENT_2_DRAFT.md"),
        "broker_execution_enabled": False,
    }
    if not a.append:
        print(json.dumps(event, indent=2))
        print("dry run: nothing appended")
        return 0
    print("appended" if append_event(event) else "already present", NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
