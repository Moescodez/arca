"""Record the owner's adoption of the current research admission gates policy (append-only, idempotent).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/record_admission_gates.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.admission_gates import POLICY  # noqa: E402
from src.research.experiment_registry import append_event  # noqa: E402



def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    policy = json.loads(POLICY.read_text())
    doc = ROOT / policy["doc"]
    NAME = f"{policy['id']}-ADOPTED-1"
    event = {"event_id": hashlib.sha256(NAME.encode()).hexdigest(), "event_type": "research_decision", "name": NAME,
             "instrument": "ALL", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"policy": str(POLICY.relative_to(ROOT)), "policy_sha256": sha(POLICY), "doc": policy["doc"],
                         "doc_sha256": sha(doc), "approval": policy["approval"], "effective": policy["adopted"],
                         "scope": policy["scope"], "supersedes": policy.get("supersedes"), "evaluator": "src/research/admission_gates.py"},
             "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    print("appended" if append_event(event) else "already present", NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
