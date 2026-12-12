"""Derive fail-closed reliability metrics from a paper-research event chain.

The calculations in this module never accept caller-supplied aggregates.  They
replay the closed paper-event schema, hash chain, and trade lifecycle before
deriving metrics.  Local ledgers remain tamper evident, not independently
immutable, and no result grants trading or account authority.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from src.research import paper_runtime as runtime


_AUTHORITY_FALSE = {
    "broker_connection": False,
    "credential_storage": False,
    "automated_execution": False,
    "system_order_authority": False,
    "evaluation_account_authorized": False,
    "live_trading_authorized": False,
}


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _profit_factor(values: Sequence[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    if losses > 0:
        return gains / losses
    return None


def _max_drawdown(values: Sequence[float]) -> float:
    peak = 0.0
    cumulative = 0.0
    drawdown = 0.0
    for value in values:
        cumulative += value
        peak = max(peak, cumulative)
        drawdown = max(drawdown, peak - cumulative)
    return drawdown


def _canonical_ledger_sha256(rows: Sequence[Mapping[str, Any]]) -> str:
    encoded = b"".join(
        (
            json.dumps(
                dict(row),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        for row in rows
    )
    return hashlib.sha256(encoded).hexdigest()


def _verify_events(
    events: Sequence[Mapping[str, Any]],
    *,
    expected_manifest_sha256: str,
    expected_strategy_version: str,
    expected_stage: str,
    expected_mode: str,
) -> list[dict[str, Any]]:
    """Verify a detached event snapshot using the runtime's closed contracts."""
    if not events:
        raise ValueError("paper event chain is empty")

    rows: list[dict[str, Any]] = []
    for position, raw in enumerate(events, start=1):
        if not isinstance(raw, Mapping):
            raise TypeError(f"paper event {position} must be a mapping")
        rows.append(dict(raw))

    ticker = runtime._ticker(rows[0].get("ticker"))
    ack_operators = {
        runtime._sha(row.get("operator_id_sha256"), "operator_id_sha256")
        for row in rows
        if row.get("event_type") == "operator_ack"
    }
    if len(ack_operators) > 1:
        raise ValueError("operator identity changed within the paper ledger")
    operator_sha = next(iter(ack_operators), runtime.ZERO_SHA256)
    validation_manifest = {
        "manifest_sha256": expected_manifest_sha256,
        "strategy_version": expected_strategy_version,
        "ticker": ticker,
        "operator_id_sha256": operator_sha,
        "observation_not_before": rows[0].get("observed_at"),
        "policy": {"integrity": {"max_recording_delay_seconds": 900}},
    }

    previous = runtime.ZERO_SHA256
    seen_ids: set[str] = set()
    source_hashes: set[str] = set()
    observation_sessions: set[str] = set()
    latest_session: str | None = None
    last_observed: datetime | None = None
    last_recorded: datetime | None = None
    trades: dict[str, dict[str, Any]] = {}

    for position, row in enumerate(rows, start=1):
        event_type = str(row.get("event_type") or "")
        if event_type not in runtime.EVENT_TYPES:
            raise ValueError(f"unknown paper event type at event {position}")
        if set(row) != runtime._COMMON_EVENT_KEYS | runtime._EVENT_FIELDS[event_type]:
            raise ValueError(f"closed paper event schema mismatch at event {position}")

        unhashed = dict(row)
        claimed = runtime._sha(unhashed.pop("event_sha256"), "event_sha256")
        if claimed != runtime._hash(unhashed):
            raise ValueError(f"paper event checksum mismatch at event {position}")
        if row.get("sequence") != position or row.get("previous_event_sha256") != previous:
            raise ValueError(f"paper hash-chain sequence mismatch at event {position}")
        if row.get("schema_version") != runtime.EVENT_SCHEMA_VERSION:
            raise ValueError(f"paper event schema version mismatch at event {position}")
        if (
            row.get("manifest_sha256") != expected_manifest_sha256
            or row.get("strategy_version") != expected_strategy_version
            or row.get("ticker") != ticker
            or row.get("stage") != expected_stage
            or row.get("mode") != expected_mode
            or row.get("research_only") is not True
        ):
            raise ValueError(f"paper event binding mismatch at event {position}")

        event_id = runtime._identifier(row.get("event_id"), "event_id")
        if event_id in seen_ids:
            raise ValueError(f"duplicate paper event_id at event {position}")
        seen_ids.add(event_id)
        if (position == 1) != (event_type == "registration"):
            raise ValueError("registration must be the unique first paper event")

        observed_text, observed = runtime._timestamp(row.get("observed_at"), "observed_at")
        recorded_text, recorded = runtime._timestamp(row.get("recorded_at"), "recorded_at")
        if observed_text != row.get("observed_at") or recorded_text != row.get("recorded_at"):
            raise ValueError(f"non-canonical paper timestamp at event {position}")
        runtime._validate_event_values(row, validation_manifest, observed)
        if observed > recorded:
            raise ValueError(f"future paper timestamp at event {position}")
        if event_type != "registration" and (recorded - observed).total_seconds() > 900:
            raise ValueError(f"backfilled paper timestamp at event {position}")
        if last_observed and observed < last_observed:
            raise ValueError(f"paper observed_at moved backwards at event {position}")
        if last_recorded and recorded < last_recorded:
            raise ValueError(f"paper recorded_at moved backwards at event {position}")

        if event_type in {"research_decision", "abstain", "outage"}:
            session = str(row["session_date"])
            if session in observation_sessions:
                raise ValueError(f"duplicate paper observation session at event {position}")
            if latest_session and session < latest_session:
                raise ValueError(f"paper session backfill at event {position}")
            observation_sessions.add(session)
            latest_session = session
        if event_type in {"paper_fill", "mark", "paper_exit"}:
            source_sha = str(row["source_record_sha256"])
            if source_sha in source_hashes:
                raise ValueError(f"duplicate paper source record at event {position}")
            source_hashes.add(source_sha)

        runtime._apply_lifecycle(row, trades, position)
        if event_type == "anchor" and (
            row.get("anchored_chain_tip_sha256") != previous
            or row.get("anchored_event_count") != position - 1
        ):
            raise ValueError(f"paper anchor mismatch at event {position}")
        previous = claimed
        last_observed = observed
        last_recorded = recorded
    return rows


def _closed_outcomes(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    decisions = {
        str(row["trade_id"]): row
        for row in rows
        if row["event_type"] == "research_decision"
    }
    fills = {
        str(row["trade_id"]): row
        for row in rows
        if row["event_type"] == "paper_fill"
    }
    outcomes: list[dict[str, Any]] = []
    for row in rows:
        if row["event_type"] != "paper_exit":
            continue
        trade_id = str(row["trade_id"])
        decision = decisions[trade_id]
        fill = fills[trade_id]
        quantity = float(row["quantity"])
        multiplier = float(row["multiplier"])
        risk = abs(
            float(fill["price"]) - float(decision["invalidation"])
        ) * quantity * multiplier
        sign = 1.0 if decision["direction"] == "long" else -1.0
        gross = sign * (float(row["price"]) - float(fill["price"])) * quantity * multiplier
        costs = sum(
            float(event[field])
            for event in (fill, row)
            for field in ("commission", "fees")
        )
        realized_r = (gross - costs) / risk
        if not math.isclose(float(row["realized_r"]), realized_r, abs_tol=1e-6):
            raise ValueError(f"paper exit realized_r mismatch for {trade_id}")
        outcomes.append(
            {
                "trade_id": trade_id,
                "regime": str(decision["regime"]),
                "realized_r": realized_r,
            }
        )
    return outcomes


def derive_prospective_metrics(
    events: Sequence[Mapping[str, Any]],
    expected_manifest_sha256: str,
    expected_strategy_version: str,
    expected_stage: str = "prospective_human_manual_paper",
    expected_mode: str = "human_manual_paper",
) -> dict[str, Any]:
    """Replay verified event rows and derive reliability-shaped paper metrics."""
    if isinstance(events, (Mapping, str, bytes)) or not isinstance(events, Sequence):
        raise TypeError("events must be a sequence of paper event mappings, not aggregates")
    manifest_sha = runtime._sha(expected_manifest_sha256, "expected_manifest_sha256")
    strategy_version = runtime._text(
        expected_strategy_version, "expected_strategy_version", maximum=200
    )
    stage = runtime._text(expected_stage, "expected_stage", maximum=100)
    mode = runtime._text(expected_mode, "expected_mode", maximum=100)
    rows = _verify_events(
        events,
        expected_manifest_sha256=manifest_sha,
        expected_strategy_version=strategy_version,
        expected_stage=stage,
        expected_mode=mode,
    )
    outcomes = _closed_outcomes(rows)
    realized = [float(item["realized_r"]) for item in outcomes]
    observed_dates = [
        runtime._timestamp(row["observed_at"], "observed_at")[1].date() for row in rows
    ]
    session_dates = {
        str(row["session_date"])
        for row in rows
        if row["event_type"] in {"research_decision", "abstain", "outage"}
    }

    decisions = [row for row in rows if row["event_type"] == "research_decision"]
    acknowledgments = [row for row in rows if row["event_type"] == "operator_ack"]
    fills = [row for row in rows if row["event_type"] == "paper_fill"]
    exits = [row for row in rows if row["event_type"] == "paper_exit"]
    reviews = [row for row in rows if row["event_type"] == "review"]

    signed_slippage: list[float] = []
    for fill in fills:
        expected = float(fill["expected_price"])
        actual = float(fill["price"])
        value = (
            (actual - expected) / expected * 10_000.0
            if fill["direction"] == "long"
            else (expected - actual) / expected * 10_000.0
        )
        if not math.isclose(float(fill["slippage_bps"]), value, abs_tol=1e-6):
            raise ValueError(f"paper fill slippage_bps mismatch for {fill['trade_id']}")
        signed_slippage.append(value)

    by_regime: dict[str, list[float]] = {}
    for outcome in outcomes:
        by_regime.setdefault(str(outcome["regime"]), []).append(float(outcome["realized_r"]))
    regime_breakdown = {
        regime: {
            "closed_trade_count": len(values),
            "net_expectancy_r": sum(values) / len(values),
            "profit_factor": _profit_factor(values),
            "max_drawdown_r": _max_drawdown(values),
        }
        for regime, values in sorted(by_regime.items())
    }

    drill_rows: dict[str, list[bool]] = {}
    for row in rows:
        if row["event_type"] == "drill":
            key = str(row["drill_type"]).strip().lower().replace("-", "_")
            drill_rows.setdefault(key, []).append(bool(row["passed"]))
    drill_passes = {key: all(values) for key, values in sorted(drill_rows.items())}
    kill_switch_passed = any(
        drill_passes.get(key) is True
        for key in ("kill_switch", "kill_switch_rehearsal")
    )
    outage_procedure_passed = any(
        drill_passes.get(key) is True
        for key in ("outage", "outage_procedure", "data_outage")
    )

    gross_profit = sum(value for value in realized if value > 0)
    concentration = (
        max((value for value in realized if value > 0), default=0.0) / gross_profit * 100.0
        if gross_profit > 0
        else None
    )
    cost_records = [*fills, *exits]
    start = min(observed_dates)
    end = max(observed_dates)
    result: dict[str, Any] = {
        "schema_version": "prospective_paper_metrics_v1",
        "stage": stage,
        "mode": mode,
        "manifest_sha256": manifest_sha,
        "strategy_version": strategy_version,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "calendar_days": (end - start).days,
        "trading_sessions": len(session_dates),
        "trade_count": len(outcomes),
        "closed_trade_count": len(outcomes),
        "net_expectancy_r": sum(realized) / len(realized) if realized else None,
        "profit_factor": _profit_factor(realized),
        "max_drawdown_r": _max_drawdown(realized),
        "max_drawdown_pct": None,
        "risk_breach_count": sum(row["event_type"] == "risk_breach" for row in rows),
        "outage_count": sum(row["event_type"] == "outage" for row in rows),
        "reconciliation_exception_count": sum(
            row["event_type"] == "reconciliation_exception" for row in rows
        ),
        "ledger_agreement": _ratio(
            sum(row["ledger_match"] is True for row in reviews), len(reviews)
        ),
        "max_pnl_concentration_pct": concentration,
        "operator_agreement": _ratio(
            sum(row["agrees_with_research"] is True for row in acknowledgments),
            len(acknowledgments),
        ),
        "operator_ack_coverage": _ratio(len(acknowledgments), len(decisions)),
        "cost_completeness": 1.0 if cost_records else None,
        "slippage_completeness": 1.0 if fills else None,
        "mean_signed_slippage_bps": (
            sum(signed_slippage) / len(signed_slippage) if signed_slippage else None
        ),
        "regime_breakdown": regime_breakdown,
        "drill_passes": drill_passes,
        "kill_switch_rehearsal_passed": kill_switch_passed,
        "outage_procedure_passed": outage_procedure_passed,
        "prospective": True,
        "decisions_timestamped_before_entry": True,
        "strategy_frozen": True,
        "immutable_ledger": False,
        "independent_reviewer_approved": False,
        "override_count": 0,
        "research_only": True,
        "tamper_evident": True,
        "event_count": len(rows),
        "chain_tip_sha256": rows[-1]["event_sha256"],
        "ledger_sha256": _canonical_ledger_sha256(rows),
        **_AUTHORITY_FALSE,
    }
    return result


def load_and_derive_prospective_metrics(manifest_path: Path) -> dict[str, Any]:
    """Load the ledger bound to a validated paper manifest and derive metrics."""
    if not isinstance(manifest_path, Path):
        raise TypeError("manifest_path must be a pathlib.Path")
    manifest = runtime._load_manifest(manifest_path)
    ledger_path = runtime._ledger_path(manifest_path, manifest)
    payload = runtime._ledger_payload(ledger_path)
    rows = runtime._rows_from_payload(payload)
    runtime._verify_rows(manifest, rows)
    metrics = derive_prospective_metrics(
        rows,
        manifest["manifest_sha256"],
        manifest["strategy_version"],
        expected_stage=runtime.STAGE,
        expected_mode=runtime.MODE,
    )
    actual_ledger_sha = hashlib.sha256(payload or b"").hexdigest()
    metrics["ledger_sha256"] = actual_ledger_sha
    metrics["manifest_path"] = str(Path(manifest_path).resolve())
    metrics["ledger_path"] = str(ledger_path.resolve())
    return metrics


__all__ = ["derive_prospective_metrics", "load_and_derive_prospective_metrics"]
