"""Append one research_decision recording MNQ-QQQFLOW-SUPPORT-v1 Amendment 3 (owner approval 2026-12-01, before the
discovery analysis). Refuses if the spec's pins do not match the files, or if any QQQFLOW RESULT.json exists.

    .venv/bin/python scripts/research/mnq_qqqflow_record_amendment3.py [--append]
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

NAME = "MNQ-QQQFLOW-SUPPORT-v1-AMENDMENT-3"
D = ROOT / "docs/research/qqq_support_flow"
SPEC = D / "SPEC_v1.json"
OUT = ROOT / "reports/research/mnq_qqqflow_support_v1"
PREVIOUS_SPEC = "3b79ff411c34cad2e49f3a67d248fc3552e92e895aed2c55c2bccada64e35de5"   # after Amendment 2
E1 = OUT / "exports/discovery/E1_NQ1_2015-2018.csv"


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
    for rel, digest in spec["engine"]["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"refused: {rel} differs from the spec pin")
    results = sorted(str(x.relative_to(ROOT)) for x in OUT.rglob("RESULT.json")) if OUT.exists() else []
    if results:
        raise SystemExit(f"refused: an outcome exists {results}")
    if not any(r.get("name") == "MNQ-QQQFLOW-SUPPORT-v1-AMENDMENT-2" for r in read_registry()):
        raise SystemExit("refused: Amendment 2 is not recorded")
    event = {
        "event_id": hashlib.sha256(NAME.encode()).hexdigest(), "event_type": "research_decision", "name": NAME,
        "strategy_id": spec["id"], "recorded_at": datetime.now(timezone.utc).isoformat(),
        "status": "SPEC_AMENDED_EXPORT_COLUMN_NAME",
        "approval": "owner 2026-12-01: 'Fix first, then run'",
        "applies_to_trials": spec["registry_ids"], "replaces_spec_sha256": PREVIOUS_SPEC, "spec_sha256": new_spec,
        "changes": {"analysis_sha256": spec["engine"]["code_sha256"]["src/research/mnq_qqqflow_analysis.py"],
                    "summary": "units_from_e1 reads 'Adverse excursion USD' as the trade drawdown, as it read 'Drawdown USD'"},
        "affects": "funded-account layer only (adverse_ticks); H1-H6 do not read this field",
        "outcome_blind": "before the discovery analysis; only column names, counts, signal prefixes, dates, entry price "
                         "range and quantity of the E1 export were inspected",
        "e1_export_sha256": sha(E1),
        "not_a_trial_registration": True, "rerun": False,
        "source": str((D / "AMENDMENT_3.md").relative_to(ROOT)), "source_sha256": sha(D / "AMENDMENT_3.md"),
        "broker_execution_enabled": False,
    }
    if not a.append:
        print(json.dumps(event, indent=2)); print("dry run: nothing appended"); return 0
    print("appended" if append_event(event) else "already present", NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
