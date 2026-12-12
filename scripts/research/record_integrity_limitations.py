"""Append INTEGRITY_LIMITED annotations to the research registry for configs/integrity_limited_files.json.

One event per dependent finding. Idempotent: an event already present (same event_id) is not appended again.
Nothing is regenerated or replaced; the events only label existing findings.
Run: OMP_NUM_THREADS=1 .venv/bin/python scripts/research/record_integrity_limitations.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event  # noqa: E402

MANIFEST = ROOT / "configs/integrity_limited_files.json"
M2K = "reports/futures/tradingview_m2k_validation"
RECON = "reports/futures/indicator_filter_experiment/reconciliation_v1"

FINDINGS = [
    {"name": "INTEGRITY-LIMITED-M2K-Q2-PREFLIGHT-1",
     "strategy_id": "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-validation-v1",
     "files": [f"{M2K}/preflight_audit.json"],
     "finding": "Outcome VALIDATION_BLOCKED_PROTOCOL_INCOMPLETE (2026-10-26) cites preflight_audit.json, whose bytes were rewritten "
                "by a test run on 2026-11-10. The registry's result_sha256 4eec90c0... is the only record of the original."},
    {"name": "INTEGRITY-LIMITED-M2K-V3-RECOMPUTATION-1",
     "strategy_id": "tv-m2k-1m-confirmed-breakout-3r-fixed-q2-independent-validation-v3",
     "files": [f"{M2K}/recovery_v1/v3_validation_result_v2.json"],
     "finding": "The v2 recomputation of the v3 Route B result (115 trades, +$216 at 1 tick, -$204 at 3 ticks, BLOCKED) was rewritten "
                "by a test run on 2026-11-10. The registered outcome cites v3_validation_result.json, which was not rewritten."},
    {"name": "INTEGRITY-LIMITED-ORC-BE-COST-RECONCILIATION-1",
     "strategy_id": "explore-opening-range-continuation-v1",
     "files": [f"{RECON}/reconciliation.json", f"{RECON}/checksums.json"],
     "finding": "The B/E per-trade cost reconciliation and its checksum seal were rewritten by a test run on 2026-11-10. The registered "
                "outcomes cite results.json, which was not rewritten."},
]


def main() -> int:
    manifest_bytes = MANIFEST.read_bytes()
    files = json.loads(manifest_bytes)["files"]
    appended = 0
    for f in FINDINGS:
        assert all(p in files for p in f["files"]), f["name"]
        affected = [{"path": p, "current_sha256": hashlib.sha256((ROOT / p).read_bytes()).hexdigest(),
                     "manifest_sha256": files[p]["current_sha256"]} for p in f["files"]]
        assert all(a["current_sha256"] == a["manifest_sha256"] for a in affected), "file changed since the manifest"
        event = {"event_id": hashlib.sha256(f["name"].encode()).hexdigest(), "event_type": "integrity_limitation",
                 "name": f["name"], "strategy_id": f["strategy_id"], "status": "INTEGRITY_LIMITED",
                 "recorded_at": datetime.now(timezone.utc).isoformat(), "affected_files": affected, "finding": f["finding"],
                 "replacement": "NONE", "effect": "may be cited with this label; cannot support validation or promotion",
                 "source": str(MANIFEST.relative_to(ROOT)), "source_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                 "broker_execution_enabled": False}
        if append_event(event):
            appended += 1
            print("appended", f["name"])
        else:
            print("already present", f["name"])
    print(f"{appended} appended")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
