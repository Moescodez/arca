"""Preregister the holiday-corrected ORB15, micro, and indicator experiments."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from src.backtest.tradingview_orb15_spec_v1_3 import (
    DEVELOPMENT_PARTITION,
    build_indicator_specs,
    build_mini_stress_specs,
    build_micro_specs,
    build_micro_stress_specs,
    build_specs,
)
from src.research.experiment_registry import append_event, read_registry, register_experiment


ROOT = Path(__file__).resolve().parents[2]
ANALYSIS = ROOT / "reports/futures/tradingview_orb15_refinement/independent_analysis.json"


def _register(spec: dict) -> bool:
    return register_experiment(
        hypothesis=(
            "A cash-opening ORB15 rule may have development-period evidence after "
            "excluding cash-closed holidays; no profitability claim"
        ),
        strategy_id=spec["strategy_id"],
        spec_sha256=spec["spec_sha256"],
        parameters=spec,
        instrument=spec["symbol"],
        timeframe=f"{spec['entry_timeframe_minutes']}min",
        partition=DEVELOPMENT_PARTITION,
        status="PREREGISTERED_EXPLORATORY_HOLIDAY_CORRECTED",
        timestamp=spec["frozen_at"],
        outcome=None,
        source="tradingview/pine/thesisforge_orb15_futures_v1_3.pine",
    )


def register_refinement() -> dict[str, int]:
    groups = {
        "holiday_corrected_base": build_specs(),
        "native_micro": build_micro_specs(),
        "native_micro_stress": build_micro_stress_specs(),
        "holiday_corrected_mini_stress": build_mini_stress_specs(),
        "bounded_indicator_confirmation": build_indicator_specs(),
    }
    result: dict[str, int] = {}
    for name, specs in groups.items():
        result[f"{name}_declared"] = len(specs)
        result[f"{name}_added"] = sum(_register(spec) for spec in specs)
    return result


def _record(spec: dict, outcome: dict) -> bool:
    registrations = [
        row for row in read_registry()
        if row.get("event_type") == "experiment_registration"
        and row.get("strategy_id") == spec["strategy_id"]
    ]
    if len(registrations) != 1:
        raise RuntimeError(
            f"expected one registration for {spec['strategy_id']}; found {len(registrations)}"
        )
    registration = registrations[0]
    digest = hashlib.sha256(
        json.dumps(outcome, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    event = {
        "event_id": hashlib.sha256(
            f"tv-refinement:{registration['experiment_id']}:{digest}".encode()
        ).hexdigest(),
        "event_type": "experiment_outcome",
        "experiment_id": registration["experiment_id"],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "status": (
            "COMPLETED_DEVELOPMENT_NATIVE_ZERO_TRADES"
            if outcome.get("metrics", {}).get("trades") == 0
            else "COMPLETED_DEVELOPMENT_NATIVE"
        ),
        "strategy_id": spec["strategy_id"],
        "spec_sha256": spec["spec_sha256"],
        "result_sha256": digest,
        "outcome": outcome,
        "source": "reports/futures/tradingview_orb15_refinement/independent_analysis.json",
        "broker_execution_enabled": False,
    }
    return append_event(event)


def record_refinement_outcomes() -> dict[str, int]:
    data = json.loads(ANALYSIS.read_text(encoding="utf-8"))
    declared = added = 0

    for spec in build_specs():
        code = spec["symbol"].split(":", 1)[1].replace("1!", "")
        family = spec["entry_family"].replace("-", "_")
        key = f"{code}_{spec['entry_timeframe_minutes']}m_{family}_{spec['target_r']}R"
        if key in data["corrected"]:
            declared += 1
            added += _record(spec, data["corrected"][key])

    for spec in build_micro_specs():
        code = spec["symbol"].split(":", 1)[1].replace("1!", "")
        family = spec["entry_family"].replace("-", "_")
        key = f"{code}_5m_{family}_3R_q{spec['contracts']}_base_slip1"
        declared += 1
        added += _record(spec, data["native_micro"][key])

    for spec in build_micro_stress_specs():
        ticks = spec["total_slippage_ticks_per_order"]
        key = f"M2K_5m_breakout_retest_3R_q10_base_slip{ticks}"
        declared += 1
        added += _record(spec, data["native_micro"][key])

    for spec in build_mini_stress_specs():
        family = spec["entry_family"].replace("-", "_")
        ticks = spec["total_slippage_ticks_per_order"]
        key = f"RTY_{spec['entry_timeframe_minutes']}m_{family}_3R_slip{ticks}"
        declared += 1
        added += _record(spec, data["holiday_corrected_mini_stress"][key])

    for spec in build_indicator_specs():
        code = spec["symbol"].split(":", 1)[1].replace("1!", "")
        confirmation = spec["entry_confirmation"]
        suffix = {
            "none": "baseline",
            "session-vwap": "vwap",
            "or-relative-volume": "rvol",
            "ema-cloud-trend": "ema",
        }[confirmation]
        key = f"{code}_5m_breakout_retest_3R_q{spec['contracts']}_{suffix}"
        if code == "M2K" and suffix in {"vwap", "ema"}:
            key += "_slip1"
        declared += 1
        added += _record(spec, data["indicator_confirmations"][key])

    return {"declared": declared, "added": added}


if __name__ == "__main__":
    print(register_refinement())
    if ANALYSIS.exists():
        print(record_refinement_outcomes())
