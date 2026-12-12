"""Checksum-chained experiment accountability registry."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.backtest.futures_candidate_specs import build_futures_candidate_specs
from src.backtest.orb_fvg_spec import build_orb_fvg_spec
from src.backtest.exploratory_futures.specs import build_exploratory_specs
from src.backtest.strategy_qualification_protocol import holm_bonferroni

PATH = ROOT / "data/research/experiment_registry.jsonl"


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def read_registry() -> list[dict[str, Any]]:
    rows, previous = [], "0" * 64
    if not PATH.exists():
        return rows
    for line in PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("previous_checksum") != previous:
            raise RuntimeError("experiment registry checksum chain is broken")
        body = {key: value for key, value in row.items() if key != "event_checksum"}
        if _hash(body) != row.get("event_checksum"):
            raise RuntimeError("experiment registry event checksum mismatch")
        rows.append(row)
        previous = row["event_checksum"]
    return rows


def append_event(event: dict[str, Any]) -> bool:
    rows = read_registry()
    if any(row["event_id"] == event["event_id"] for row in rows):
        return False
    previous = rows[-1]["event_checksum"] if rows else "0" * 64
    row = {**event, "previous_checksum": previous}
    row["event_checksum"] = _hash(row)
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return True


def register_experiment(*, hypothesis: str, strategy_id: str, spec_sha256: str | None,
                        parameters: dict[str, Any], instrument: str, timeframe: str,
                        partition: str, status: str, timestamp: str,
                        outcome: dict[str, Any] | None = None, source: str) -> bool:
    identity = {"strategy_id": strategy_id, "spec_sha256": spec_sha256, "instrument": instrument,
                "timeframe": timeframe, "partition": partition, "timestamp": timestamp}
    experiment_id = _hash(identity)
    event = {"event_id": _hash({"event": "registration", "experiment_id": experiment_id}),
             "event_type": "experiment_registration", "experiment_id": experiment_id,
             "recorded_at": datetime.now(timezone.utc).isoformat(), "historical_status": status,
             "hypothesis": hypothesis, "strategy_id": strategy_id, "spec_sha256": spec_sha256,
             "parameters": parameters, "instrument": instrument, "timeframe": timeframe,
             "dataset_partition": partition, "experiment_timestamp": timestamp,
             "outcome": outcome, "source": source, "broker_execution_enabled": False}
    return append_event(event)


def record_experiment_outcome(*, strategy_id: str, plan_sha256: str,
                              outcome: dict[str, Any], status: str,
                              source: str, recorded_at: str) -> bool:
    """Append one idempotent outcome linked to a preregistered plan/configuration."""
    matches = [row for row in read_registry()
               if row.get("event_type") == "experiment_registration"
               and row.get("strategy_id") == strategy_id
               and row.get("parameters", {}).get("plan_sha256") == plan_sha256]
    if len(matches) != 1:
        raise RuntimeError(f"expected one preregistration for {strategy_id}; found {len(matches)}")
    registration = matches[0]
    result_sha256 = _hash(outcome)
    event = {
        "event_id": _hash({"event": "outcome", "experiment_id": registration["experiment_id"],
                           "result_sha256": result_sha256}),
        "event_type": "experiment_outcome",
        "experiment_id": registration["experiment_id"],
        "recorded_at": recorded_at,
        "status": status,
        "strategy_id": strategy_id,
        "plan_sha256": plan_sha256,
        "result_sha256": result_sha256,
        "outcome": outcome,
        "source": source,
        "broker_execution_enabled": False,
    }
    return append_event(event)


def record_spec_experiment_outcome(*, strategy_id: str, spec_sha256: str,
                                   outcome: dict[str, Any], status: str,
                                   source: str, recorded_at: str) -> bool:
    """Append an idempotent outcome linked by the registry's spec digest.

    Newer native-platform experiments use ``spec_sha256`` directly rather
    than nesting a second plan digest inside the parameters.  Requiring one
    exact registration keeps result events from being attached ambiguously.
    """
    matches = [row for row in read_registry()
               if row.get("event_type") == "experiment_registration"
               and row.get("strategy_id") == strategy_id
               and row.get("spec_sha256") == spec_sha256]
    if len(matches) != 1:
        raise RuntimeError(f"expected one preregistration for {strategy_id}; found {len(matches)}")
    registration = matches[0]
    result_sha256 = _hash(outcome)
    event = {
        "event_id": _hash({"event": "outcome", "experiment_id": registration["experiment_id"],
                           "result_sha256": result_sha256}),
        "event_type": "experiment_outcome",
        "experiment_id": registration["experiment_id"],
        "recorded_at": recorded_at,
        "status": status,
        "strategy_id": strategy_id,
        "spec_sha256": spec_sha256,
        "result_sha256": result_sha256,
        "outcome": outcome,
        "source": source,
        "broker_execution_enabled": False,
    }
    return append_event(event)


def record_spec_outcome_correction(*, strategy_id: str, spec_sha256: str,
                                   superseded_result_sha256: str,
                                   replacement_result_sha256: str,
                                   reason: str, source: str,
                                   recorded_at: str) -> bool:
    """Append an immutable link from a bad outcome event to its replacement.

    Outcome rows are never edited or deleted.  A correction is accepted only
    when both result digests already belong to the same uniquely registered
    experiment, which makes the canonical replacement explicit and auditable.
    """
    registrations = [row for row in read_registry()
                     if row.get("event_type") == "experiment_registration"
                     and row.get("strategy_id") == strategy_id
                     and row.get("spec_sha256") == spec_sha256]
    if len(registrations) != 1:
        raise RuntimeError(
            f"expected one preregistration for {strategy_id}; found {len(registrations)}"
        )
    if superseded_result_sha256 == replacement_result_sha256:
        raise ValueError("superseded and replacement result digests must differ")
    registration = registrations[0]
    outcomes = [row for row in read_registry()
                if row.get("event_type") == "experiment_outcome"
                and row.get("experiment_id") == registration["experiment_id"]]
    available = {row.get("result_sha256") for row in outcomes}
    missing = {
        superseded_result_sha256,
        replacement_result_sha256,
    } - available
    if missing:
        raise RuntimeError(f"correction references unknown outcome digest(s): {sorted(missing)}")
    event = {
        "event_id": _hash({
            "event": "outcome_correction",
            "experiment_id": registration["experiment_id"],
            "superseded_result_sha256": superseded_result_sha256,
            "replacement_result_sha256": replacement_result_sha256,
        }),
        "event_type": "experiment_outcome_correction",
        "experiment_id": registration["experiment_id"],
        "recorded_at": recorded_at,
        "status": "SUPERSEDED_INVALID_EXPORT",
        "strategy_id": strategy_id,
        "spec_sha256": spec_sha256,
        "superseded_result_sha256": superseded_result_sha256,
        "replacement_result_sha256": replacement_result_sha256,
        "reason": reason,
        "source": source,
        "broker_execution_enabled": False,
    }
    return append_event(event)


def reconstruct_existing() -> dict[str, Any]:
    added = 0
    candidate_report = json.loads((ROOT / "reports/futures/futures_candidate_backtests.json").read_text())
    exploratory_report = json.loads((ROOT / "reports/futures/exploratory_next_generation/development_report.json").read_text())
    orb_report = json.loads((ROOT / "reports/futures/orb_fvg_baseline_report.json").read_text())
    for spec in build_futures_candidate_specs():
        for product in ("ES", "NQ"):
            result = candidate_report["results"][spec["candidate_id"]]["products"][product]
            added += register_experiment(hypothesis=str(spec.get("knowledge_hypothesis")), strategy_id=spec["candidate_id"],
                spec_sha256=spec["spec_sha256"], parameters=spec, instrument=product, timeframe="1min/5min",
                partition="development+validation; holdout sealed", status="RECONSTRUCTED_VERIFIED",
                timestamp=spec["frozen_at"], outcome=result, source="reports/futures/futures_candidate_backtests.json")
    for spec in build_exploratory_specs():
        for product in ("ES", "NQ"):
            result = exploratory_report["results"][spec["candidate_id"]]["products"][product]
            added += register_experiment(hypothesis=str(spec.get("knowledge_basis")), strategy_id=spec["candidate_id"],
                spec_sha256=spec["spec_sha256"], parameters=spec, instrument=product, timeframe="1min/5min",
                partition="development_only", status="RECONSTRUCTED_VERIFIED", timestamp=spec["frozen_at"],
                outcome=result, source="reports/futures/exploratory_next_generation/development_report.json")
    orb = build_orb_fvg_spec()
    for product in ("ES", "NQ"):
        added += register_experiment(hypothesis="ORB breakout with HTF, volume and FVG confirmation",
            strategy_id=orb["spec_version"], spec_sha256=orb["spec_sha256"], parameters=orb,
            instrument=product, timeframe="1min/5min", partition="development+validation; holdout sealed",
            status="RECONSTRUCTED_VERIFIED", timestamp="unknown_before_result",
            outcome=orb_report["results"][product], source="reports/futures/orb_fvg_baseline_report.json")
    added += register_experiment(hypothesis="Five-year daily pattern discovery study",
        strategy_id="daily-pattern-study-pre-registry", spec_sha256=None,
        parameters={"known": "costed next-open replay", "missing": "complete historical trial-family metadata"},
        instrument="SPY,QQQ,SOXL,SOXS,NVDA,AMD", timeframe="1d", partition="historical 5y",
        status="PARTIALLY_RECONSTRUCTED", timestamp="unknown",
        outcome={"valid_trades": 552, "win_rate": .471, "expectancy_r": -.038, "qualification": "rejected"},
        source="docs/STRATEGY_DISCOVERY_VALIDATION.md")
    rows = read_registry()
    historical = [row for row in rows if row["event_type"] == "experiment_registration" and
                  row["dataset_partition"] != "prospective_post_2026-10-23"]
    return {"added": added, "historical_experiments": len(historical),
            "partially_reconstructed": sum(row["historical_status"] == "PARTIALLY_RECONSTRUCTED" for row in historical),
            "registry_events": len(rows), "ledger_tip_checksum": rows[-1]["event_checksum"] if rows else "0" * 64}


def ensure_prospective_registered(strategy: dict[str, Any]) -> None:
    for product in ("ES", "NQ"):
        register_experiment(hypothesis="Prospective OR continuation; elevated RVOL is explanatory and fixed at 1.5",
            strategy_id=strategy["candidate_id"], spec_sha256=strategy["spec_sha256"], parameters=strategy,
            instrument=product, timeframe="1min/5min", partition="prospective_post_2026-10-23",
            status="PREREGISTERED_PROSPECTIVE", timestamp="2026-10-25T00:00:00-04:00", outcome=None,
            source="src/research/prospective_futures_collector.py")


def registry_multiple_testing(alpha: float = .05) -> dict[str, Any]:
    rows = [row for row in read_registry() if row["event_type"] == "experiment_registration"]
    pvalues = {row["experiment_id"]: float(row["outcome"]["p_value"]) for row in rows
               if isinstance(row.get("outcome"), dict) and row["outcome"].get("p_value") is not None}
    corrected = holm_bonferroni(pvalues, alpha)
    return {"registered_trials": len(rows), "trials_with_p_values": len(pvalues),
            "metadata_complete": all(row["historical_status"] != "PARTIALLY_RECONSTRUCTED" for row in rows),
            "correction": corrected,
            "qualification_ready": len(rows) > 0 and len(pvalues) == len(rows) and
                                   all(row["historical_status"] != "PARTIALLY_RECONSTRUCTED" for row in rows)}
