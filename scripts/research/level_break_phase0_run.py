"""Run ARCA-LEVEL-BREAK-FORECAST-v1 Phase 0 once on the stored QQQFLOW discovery EVENTS export.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/level_break_phase0_run.py

Refuses unless the spec matches its sha file, every pinned file matches, the input export matches its pinned sha,
both diagnostics are registered, and no result exists yet.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC = ROOT / "docs/research/level_break_forecaster/PHASE0_SPEC_v1.json"
OUT = ROOT / "reports/research/level_break_forecast_v1/phase0"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    spec = json.loads(SPEC.read_text())
    if sha(SPEC) != (SPEC.parent / "PHASE0_SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from PHASE0_SPEC_v1.sha256")
    for rel, digest in spec["code_sha256"].items():
        if sha(ROOT / rel) != digest:
            raise SystemExit(f"frozen code changed: {rel}")
    src = ROOT / spec["input"]["path"]
    if sha(src) != spec["input"]["sha256"]:
        raise SystemExit("input export differs from its pinned sha")
    from src.research.experiment_registry import read_registry
    regs = {r.get("strategy_id"): r.get("spec_sha256") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    missing = [i for i in spec["registry_ids"] if regs.get(i) != sha(SPEC)]
    if missing:
        raise SystemExit(f"not registered under this spec: {missing}")
    if (OUT / "RESULT.json").exists():
        raise SystemExit("Phase 0 already ran: runs once")

    from src.research import mnq_qqqflow_analysis as A
    from src.research import level_break_phase0 as P
    result = {"study": spec["id"], "phase": 0, "spec_sha256": sha(SPEC), "input_sha256": sha(src),
              **P.analyse(P.load_events(A.read_rows(src))),
              "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "broker_execution_enabled": False}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "RESULT.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
    show = {k: result[k] for k in ("counts", "p_raw", "p_holm", "d1_pass", "d2_pass", "proceed_to_phase1")}
    show["D2"] = {k: result["D2"][k] for k in ("n", "delta_mean", "delta_ci95", "auc_price", "auc_flow")}
    show["mh_or"] = {"H1": result["D1"]["H1"]["mh_or"], "H4": result["D1"]["H4"]["mh_or"]}
    print(json.dumps(show, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
