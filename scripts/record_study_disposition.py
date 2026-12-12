#!/usr/bin/env python3
"""Record the conclusion of a verified market study in Arca's experiment registry.

Refuses unless verification.json says PASSED and the sealed files still match, so a
conclusion can never outlive its evidence. Safe to repeat: registry events are
idempotent and an existing DISPOSITION.json is never replaced. Usage:

    .venv/bin/python scripts/record_study_disposition.py --market MES --file conclusion.json

The file holds status, conclusion, next_question and comparisons.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_market_study as study  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

REQUIRED = ("status", "conclusion", "next_question", "comparisons")


def seal_is_intact(folder):
    sealed = json.loads((folder / "CHECKSUMS.json").read_text())
    return all(w.sha(folder / name) == digest for name, digest in sealed.items())


def record(market, content):
    missing = [key for key in REQUIRED if not content.get(key)]
    if missing:
        raise ValueError(f"Disposition is missing: {missing}")
    folder = study.study_folder(market)
    if w.read(folder / "verification.json")["verification"] != "PASSED":
        raise ValueError("Study verification did not pass; no conclusion recorded")
    if not seal_is_intact(folder):
        raise ValueError("Study files no longer match CHECKSUMS.json; no conclusion recorded")
    path = folder / "DISPOSITION.json"
    if not path.exists():
        w.write(path, {**content, "market": market, "verification_sha256": w.sha(folder / "verification.json"),
                       "results_sha256": w.sha(folder / "results.json"), "promotion_allowed": False,
                       "independent_validation": "NOT_ESTABLISHED", "broker_execution_enabled": False,
                       "recorded_at": datetime.now(timezone.utc).isoformat()})
    saved, source_sha = w.read(path), w.sha(path)
    plan, events = w.read(folder / "registration.json"), registry.read_registry()
    added = 0
    for preset in plan["presets"]:
        outcome = next(e for e in events if e["event_type"] == "experiment_outcome"
                       and e.get("plan_sha256") == preset["plan_sha256"])
        added += registry.append_event({
            "event_id": hashlib.sha256(json.dumps(["disposition", outcome["event_id"]]).encode()).hexdigest(),
            "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"],
            "outcome_event_id": outcome["event_id"], "result_sha256": outcome["result_sha256"],
            "strategy_id": preset["config"]["id"], "spec_sha256": plan["spec_sha256"], "status": saved["status"],
            "next_question": saved["next_question"], "source": str(path.relative_to(ROOT)), "source_sha256": source_sha,
            "recorded_at": saved["recorded_at"], "broker_execution_enabled": False})
    sealed = json.loads((folder / "CHECKSUMS.json").read_text())
    sealed["DISPOSITION.json"] = source_sha
    (folder / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    return added


def superseded_presets(market):
    """15-minute results from the frozen signals, which omit the 10:00 bar."""
    if market == "MNQ":
        template = "TF-LOCAL-HTF-{family}-15-{exit}-v2"
    else:
        template = "TF-CLAUDE-HTF-" + market + "-{family}-15-{exit}-v1"
    return [template.format(family=f, exit=x) for f in w.FAMILIES for x in ("2R", "3R")]


def supersede(market):
    """Mark earlier outcomes as replaced. Rows and files stay, because evidence is append-only."""
    path = study.study_folder(market) / "DISPOSITION.json"
    saved, source_sha = w.read(path), w.sha(path)
    added = 0
    for strategy in superseded_presets(market):
        for outcome in [e for e in registry.read_registry() if e["event_type"] == "experiment_outcome" and e.get("strategy_id") == strategy]:
            added += registry.append_event({
                "event_id": hashlib.sha256(json.dumps(["superseded", outcome["event_id"]]).encode()).hexdigest(),
                "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"],
                "outcome_event_id": outcome["event_id"], "result_sha256": outcome["result_sha256"], "strategy_id": strategy,
                "status": "SUPERSEDED_SIGNAL_DEFECT", "reason": "Frozen signals omitted the 10:00 15-minute bar; see the v2 study",
                "source": str(path.relative_to(ROOT)), "source_sha256": source_sha,
                "recorded_at": saved["recorded_at"], "broker_execution_enabled": False})
    return added


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", required=True, choices=sorted(study.MARKETS))
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--supersede", action="store_true", help="Also mark the earlier 15-minute outcomes as replaced.")
    args = parser.parse_args()
    added = record(args.market, json.loads(args.file.read_text()))
    print(f"✅ {added} disposition events added to the registry")
    if args.supersede:
        print(f"✅ {supersede(args.market)} earlier outcomes marked as superseded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
