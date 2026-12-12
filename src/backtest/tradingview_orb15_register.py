"""Idempotently preregister the corrected 36-trial TradingView ORB15 batch."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from src.backtest.tradingview_orb15_spec import DEVELOPMENT_PARTITION, build_specs
from src.research.experiment_registry import append_event, read_registry, register_experiment


ROOT = Path(__file__).resolve().parents[2]
MATRIX_RESULTS = ROOT / "reports/futures/tradingview_orb15/matrix_results.json"


def register_first_batch() -> dict[str, int]:
    added = 0
    specs = build_specs()
    for spec in specs:
        added += register_experiment(
            hypothesis="A bounded 15-minute OR entry rule may have development-period futures edge; no profitability claim",
            strategy_id=spec["strategy_id"],
            spec_sha256=spec["spec_sha256"],
            parameters=spec,
            instrument=spec["symbol"],
            timeframe=f'{spec["entry_timeframe_minutes"]}min',
            partition=DEVELOPMENT_PARTITION,
            status="PREREGISTERED_EXPLORATORY",
            timestamp=spec["frozen_at"],
            outcome=None,
            source="tradingview/pine/thesisforge_orb15_futures_v1.pine",
        )
    return {"declared": len(specs), "added": added}


def record_completed_subset() -> dict[str, int]:
    outcomes = {
        "es": {"status": "COMPLETED_DEVELOPMENT_BASELINE", "trades": 21, "net_pnl_usd": -1880.0,
               "win_rate_pct": 28.5714, "profit_factor": 0.72148, "max_drawdown_usd": 3555.0,
               "expectancy_usd": -89.5238,
               "native_export": "reports/futures/tradingview_orb15/native_exports/ES1_1m_confirmed_breakout_2R_baseline.csv"},
        "nq": {"status": "COMPLETED_DEVELOPMENT_BASELINE_ZERO_TRADES", "trades": 0,
               "net_pnl_usd": 0.0, "win_rate_pct": None, "profit_factor": None,
               "max_drawdown_usd": 0.0, "expectancy_usd": None,
               "native_export": None},
        "rty": {"status": "COMPLETED_DEVELOPMENT_BASELINE", "trades": 44, "net_pnl_usd": 1815.0,
                "win_rate_pct": 43.1818, "profit_factor": 1.18473, "max_drawdown_usd": 2247.5,
                "expectancy_usd": 41.25,
                "native_export": "reports/futures/tradingview_orb15/native_exports/RTY1_1m_confirmed_breakout_2R_baseline.csv"},
    }
    registrations = read_registry()
    added = 0
    for product, outcome in outcomes.items():
        strategy_id = f"tv-orb15-{product}-1m-confirmed-breakout-2r-v1_2"
        matches = [row for row in registrations if row.get("event_type") == "experiment_registration"
                   and row.get("strategy_id") == strategy_id]
        if len(matches) != 1:
            raise RuntimeError(f"expected one v1.2 registration for {strategy_id}; found {len(matches)}")
        registration = matches[0]
        digest = hashlib.sha256(json.dumps(outcome, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        event = {
            "event_id": hashlib.sha256(f"tv-outcome:{registration['experiment_id']}:{digest}".encode()).hexdigest(),
            "event_type": "experiment_outcome",
            "experiment_id": registration["experiment_id"],
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "status": outcome["status"],
            "strategy_id": strategy_id,
            "spec_sha256": registration["spec_sha256"],
            "result_sha256": digest,
            "outcome": outcome,
            "source": "reports/futures/tradingview_orb15/REPORT.md",
            "broker_execution_enabled": False,
        }
        added += append_event(event)
    return {"declared": len(outcomes), "added": added}


def record_completed_matrix() -> dict[str, int]:
    """Append the 33 newly completed base cells without duplicating baselines."""

    matrix = json.loads(MATRIX_RESULTS.read_text(encoding="utf-8"))
    registry = read_registry()
    registrations = {
        row["strategy_id"]: row
        for row in registry
        if row.get("event_type") == "experiment_registration"
        and row.get("strategy_id", "").startswith("tv-orb15-")
    }
    completed = {
        row["strategy_id"]
        for row in registry
        if row.get("event_type") == "experiment_outcome"
        and row.get("strategy_id", "").startswith("tv-orb15-")
    }
    added = 0
    skipped_existing = 0
    for row in matrix["results"]:
        strategy_id = (
            f"tv-orb15-{row['product'].lower()}-{row['timeframe_minutes']}m-"
            f"{row['entry_family'].replace('_', '-')}-{row['target_r']}r-v1_2"
        )
        if strategy_id in completed:
            skipped_existing += 1
            continue
        registration = registrations.get(strategy_id)
        if registration is None:
            raise RuntimeError(f"missing preregistration for {strategy_id}")
        outcome = {
            **row,
            "status": (
                "COMPLETED_DEVELOPMENT_ZERO_TRADES"
                if row["trades"] == 0
                else "COMPLETED_DEVELOPMENT"
            ),
            "source": "TradingView Premium native Deep Backtesting",
            "validation_and_holdout_accessed": False,
            "broker_execution_enabled": False,
        }
        digest = hashlib.sha256(
            json.dumps(outcome, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        event = {
            "event_id": hashlib.sha256(
                f"tv-matrix-outcome:{registration['experiment_id']}:{digest}".encode()
            ).hexdigest(),
            "event_type": "experiment_outcome",
            "experiment_id": registration["experiment_id"],
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "status": outcome["status"],
            "strategy_id": strategy_id,
            "spec_sha256": registration["spec_sha256"],
            "result_sha256": digest,
            "outcome": outcome,
            "source": "reports/futures/tradingview_orb15/matrix_results.json",
            "broker_execution_enabled": False,
        }
        added += append_event(event)
    return {
        "declared": len(matrix["results"]),
        "added": added,
        "skipped_existing": skipped_existing,
    }


if __name__ == "__main__":
    print(register_first_batch())
    print(record_completed_subset())
    print(record_completed_matrix())

