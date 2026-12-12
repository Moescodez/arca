#!/usr/bin/env python3
"""MOMVOL-CENSUS-v1 registration (owner approval R-2, 2026-11-20). No price data is read.

    .venv/bin/python scripts/research/momvol_census_register.py --dry-run     # rows on a registry COPY
    .venv/bin/python scripts/research/momvol_census_register.py --approved    # real: 2 trials + family-A reservation decision
    .venv/bin/python scripts/research/momvol_census_register.py --check       # 0 if registered with the current pinned files

The pinned files are hashed into one spec digest; any later change gives a different digest and --check fails, so the
launcher refuses to run a census that is not the registered one.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402

TIMESTAMP = "2026-11-20"
PINNED = ["docs/research/momentum_volume/CENSUS_SPEC_v1.json", "src/research/momvol.py", "src/research/momvol_census.py",
          "src/research/momvol_census_hooks.py", "tradingview/pine/src/momvol_census_core_v1.pine",
          "tradingview/pine/arca_momvol_census_selftest_v1.pine", "tradingview/pine/arca_momvol_census_es5_discovery_v1.pine",
          "scripts/tradingview/build_momvol_census.py", "tests/test_momvol_census.py"]
TRIALS = {
    "MOMVOL-CENSUS-v1-S1": "S1 census: after a top-tercile 15-min move with top-tercile relative volume, ES continues in the move's "
                           "direction over 15/30/60/90 min by more than matched random events (one-sided, Holm over 4 horizons); "
                           "net of costs reported. Decision rule in CENSUS_SPEC_v1.json.",
    "MOMVOL-CENSUS-v1-S2": "S2 condition map: the same continuation by time of day, causal volatility tercile, side, year and relative-"
                           "volume tercile (descriptive, Holm within factor).",
}
RESERVATION = "EDGE-DISCOVERY-A-ES-2019-2022-RESERVATION-v1"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pins() -> dict:
    return {f: sha(ROOT / f) for f in PINNED}


def spec_sha() -> str:
    return hashlib.sha256(json.dumps(pins(), sort_keys=True).encode()).hexdigest()


def kwargs(trial: str) -> dict:
    return dict(hypothesis=TRIALS[trial], strategy_id=trial, spec_sha256=spec_sha(), instrument="ES (CME_MINI:ES1! 5m RTH, unadjusted)",
                timeframe="5m", partition="discovery ES 2011-11-21..2018-12-14 (outcome-free for intraday rules)", status="PREREGISTERED",
                timestamp=TIMESTAMP, parameters={"role": "DESCRIPTIVE_DISCOVERY", "family": "EDGE-DISCOVERY-A-MOMVOL", "stage": trial[-2:],
                                                 "pinned_files": pins(), "evidence_grade": "TradingView-native aggregate records; descriptive",
                                                 "broker_execution_enabled": False},
                source="scripts/research/momvol_census_register.py")


def reservation() -> dict:
    ev = {"event_type": "research_decision", "decision_id": RESERVATION, "instrument": "ES (and its micro MES)",
          "reserved_dates": "2019-01-02..2022-10-21 (ES1! 5m RTH)", "reserved_for": "edge-discovery family A independent historical check of at most 2 frozen candidates",
          "state": "CLAIMED (data policy v2.1 classification approved by the owner 2026-11-20)", "rule": "no family-A discovery, census or grid may read these dates",
          "owner_approval": "approve R-1, R-2 and P-TV (2026-11-20)", "spec_sha256": spec_sha(), "recorded_at": TIMESTAMP,
          "broker_execution_enabled": False}
    ev["event_id"] = hashlib.sha256(json.dumps(["edge-a-es-reservation", spec_sha()]).encode()).hexdigest()
    return ev


def registered(rows) -> dict:
    return {r["strategy_id"]: r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in TRIALS}


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--approved", action="store_true")
    g.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.approved:
        raise SystemExit("refused: owner withdrew the R-2 census approval on 2026-11-22; nothing was written")
    if a.check:
        regs = registered(registry.read_registry())
        ok = len(regs) == 2 and all(r["spec_sha256"] == spec_sha() for r in regs.values())
        print("REGISTERED with current pinned files" if ok else f"NOT READY: {len(regs)}/2 registered; current spec {spec_sha()[:12]}")
        return 0 if ok else 1
    if registered(registry.read_registry()):
        raise SystemExit("refused: MOMVOL-CENSUS-v1 is already (partly) registered")
    if a.dry_run:
        tmp = Path(tempfile.mkdtemp()) / "experiment_registry.jsonl"
        shutil.copy2(registry.PATH, tmp)
        before, old = sha(registry.PATH), registry.PATH
        registry.PATH = tmp
        try:
            for t in TRIALS:
                registry.register_experiment(**kwargs(t))
            registry.append_event(reservation())
            rows = registry.read_registry()[-3:]
        finally:
            registry.PATH = old
        print(json.dumps({"dry_run": True, "real_registry_unchanged": sha(registry.PATH) == before, "spec_sha256": spec_sha(),
                          "rows": [{k: r.get(k) for k in ("event_type", "event_id", "experiment_id", "strategy_id", "decision_id", "spec_sha256")}
                                   for r in rows]}, indent=1))
        return 0
    out = [registry.register_experiment(**kwargs(t)) for t in TRIALS] + [registry.append_event(reservation())]
    print(json.dumps({"registered": list(TRIALS), "reservation": RESERVATION, "spec_sha256": spec_sha(), "written": out}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
