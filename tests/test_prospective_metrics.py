"""Prospective metrics must come only from a verified paper-event chain."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.research import paper_runtime as runtime
from src.research.prospective_metrics import (
    derive_prospective_metrics,
    load_and_derive_prospective_metrics,
)


MANIFEST_SHA = "a" * 64
STRATEGY_VERSION = "strategy-v1"
OPERATOR_SHA = "b" * 64
STAGE = "prospective_human_manual_paper"
POLICY_PATH = Path(__file__).resolve().parents[1] / "configs" / "paper_research_policy.json"


def _append(
    rows: list[dict],
    event_type: str,
    event_id: str,
    observed_at: str,
    fields: dict,
    *,
    manifest_sha: str,
    stage: str,
) -> dict:
    observed = runtime._timestamp(observed_at, "observed_at")[1]
    recorded = observed.replace(second=30).isoformat()
    row = {
        "schema_version": runtime.EVENT_SCHEMA_VERSION,
        "sequence": len(rows) + 1,
        "previous_event_sha256": rows[-1]["event_sha256"] if rows else runtime.ZERO_SHA256,
        "event_id": event_id,
        "event_type": event_type,
        "ticker": "QQQ",
        "observed_at": observed.isoformat(),
        "recorded_at": recorded,
        "manifest_sha256": manifest_sha,
        "strategy_version": STRATEGY_VERSION,
        "stage": stage,
        "mode": runtime.MODE,
        "research_only": True,
        **fields,
    }
    row["event_sha256"] = runtime._hash(row)
    rows.append(row)
    return row


def _events(
    *,
    manifest_sha: str = MANIFEST_SHA,
    stage: str = STAGE,
    slippage_bps: float = 10.0,
    first_realized_r: float = 46.0 / 51.0,
) -> list[dict]:
    rows: list[dict] = []
    _append(
        rows,
        "registration",
        "registration:paper",
        "2026-01-01T14:00:00+00:00",
        {"note": "Manual prospective paper research registration event."},
        manifest_sha=manifest_sha,
        stage=stage,
    )
    decision = _append(
        rows,
        "research_decision",
        "decision:t1",
        "2026-01-02T14:00:00+00:00",
        {
            "trade_id": "t1",
            "session_date": "2026-01-02",
            "direction": "long",
            "regime": "neutral",
            "thesis": "Frozen long paper thesis with a causal evidence snapshot.",
            "signal_snapshot_sha256": "1" * 64,
            "planned_entry": 100.0,
            "invalidation": 95.0,
            "target": 110.0,
            "max_risk_r": 1.0,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    ack = _append(
        rows,
        "operator_ack",
        "ack:t1",
        "2026-01-02T14:01:00+00:00",
        {
            "trade_id": "t1",
            "parent_event_id": decision["event_id"],
            "parent_event_sha256": decision["event_sha256"],
            "operator_id_sha256": OPERATOR_SHA,
            "accepted": True,
            "agrees_with_research": True,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    fill = _append(
        rows,
        "paper_fill",
        "fill:t1",
        "2026-01-02T14:02:00+00:00",
        {
            "trade_id": "t1",
            "parent_event_id": ack["event_id"],
            "parent_event_sha256": ack["event_sha256"],
            "session_date": "2026-01-02",
            "direction": "long",
            "regime": "neutral",
            "price": 100.1,
            "expected_price": 100.0,
            "quantity": 10.0,
            "multiplier": 1.0,
            "commission": 1.0,
            "fees": 0.5,
            "slippage_bps": slippage_bps,
            "source_record_sha256": "2" * 64,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    breach = _append(
        rows,
        "risk_breach",
        "breach:t1",
        "2026-01-02T14:03:00+00:00",
        {
            "trade_id": "t1",
            "parent_event_id": fill["event_id"],
            "parent_event_sha256": fill["event_sha256"],
            "breach_code": "risk_limit",
            "limit_value": 1.0,
            "observed_value": 1.1,
            "action_taken": "Recorded the exception and retained no order authority.",
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    reconciliation = _append(
        rows,
        "reconciliation_exception",
        "reconciliation:t1",
        "2026-01-02T14:04:00+00:00",
        {
            "trade_id": "t1",
            "parent_event_id": breach["event_id"],
            "parent_event_sha256": breach["event_sha256"],
            "exception_code": "price_check",
            "expected_value": "100.10",
            "observed_value": "100.10",
            "resolution": "Matched the imported source record manually.",
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    _append(
        rows,
        "paper_exit",
        "exit:t1",
        "2026-01-02T14:05:00+00:00",
        {
            "trade_id": "t1",
            "parent_event_id": reconciliation["event_id"],
            "parent_event_sha256": reconciliation["event_sha256"],
            "session_date": "2026-01-02",
            "price": 105.0,
            "quantity": 10.0,
            "multiplier": 1.0,
            "commission": 1.0,
            "fees": 0.5,
            "realized_r": first_realized_r,
            "exit_reason": "Frozen exit rule completed the paper observation.",
            "source_record_sha256": "3" * 64,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    decision = _append(
        rows,
        "research_decision",
        "decision:t2",
        "2026-01-03T14:00:00+00:00",
        {
            "trade_id": "t2",
            "session_date": "2026-01-03",
            "direction": "long",
            "regime": "high_volatility",
            "thesis": "Second frozen paper thesis used to measure a losing outcome.",
            "signal_snapshot_sha256": "4" * 64,
            "planned_entry": 50.0,
            "invalidation": 45.0,
            "target": 60.0,
            "max_risk_r": 1.0,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    ack = _append(
        rows,
        "operator_ack",
        "ack:t2",
        "2026-01-03T14:01:00+00:00",
        {
            "trade_id": "t2",
            "parent_event_id": decision["event_id"],
            "parent_event_sha256": decision["event_sha256"],
            "operator_id_sha256": OPERATOR_SHA,
            "accepted": True,
            "agrees_with_research": True,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    fill = _append(
        rows,
        "paper_fill",
        "fill:t2",
        "2026-01-03T14:02:00+00:00",
        {
            "trade_id": "t2",
            "parent_event_id": ack["event_id"],
            "parent_event_sha256": ack["event_sha256"],
            "session_date": "2026-01-03",
            "direction": "long",
            "regime": "high_volatility",
            "price": 50.05,
            "expected_price": 50.0,
            "quantity": 10.0,
            "multiplier": 1.0,
            "commission": 1.0,
            "fees": 0.5,
            "slippage_bps": 10.0,
            "source_record_sha256": "5" * 64,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    _append(
        rows,
        "paper_exit",
        "exit:t2",
        "2026-01-03T14:03:00+00:00",
        {
            "trade_id": "t2",
            "parent_event_id": fill["event_id"],
            "parent_event_sha256": fill["event_sha256"],
            "session_date": "2026-01-03",
            "price": 47.0,
            "quantity": 10.0,
            "multiplier": 1.0,
            "commission": 1.0,
            "fees": 0.5,
            "realized_r": -33.5 / 50.5,
            "exit_reason": "Frozen invalidation logic closed the paper observation.",
            "source_record_sha256": "6" * 64,
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    _append(
        rows,
        "outage",
        "outage:1",
        "2026-01-04T14:00:00+00:00",
        {
            "session_date": "2026-01-04",
            "reason": "Required source was unavailable during the observation window.",
            "source_name": "market_data",
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    _append(
        rows,
        "review",
        "review:1",
        "2026-01-04T14:01:00+00:00",
        {
            "review_scope": "ledger",
            "trade_id": None,
            "ledger_match": True,
            "independent": False,
            "approved": False,
            "reviewer_id_sha256": "7" * 64,
            "findings": "Local review matched the ledger but grants no independent approval.",
        },
        manifest_sha=manifest_sha,
        stage=stage,
    )
    for minute, drill_type in ((2, "kill_switch"), (3, "outage_procedure")):
        _append(
            rows,
            "drill",
            f"drill:{drill_type}",
            f"2026-01-04T14:0{minute}:00+00:00",
            {
                "drill_type": drill_type,
                "passed": True,
                "notes": "Manual research-only procedure completed successfully.",
            },
            manifest_sha=manifest_sha,
            stage=stage,
        )
    return rows


def _write_manifest(tmp_path: Path) -> tuple[Path, Path]:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    configuration = {"tickers": ["QQQ"], "entry_rule": "manual_paper"}
    identity_manifest = {
        "implementation_hashes_complete": True,
        "configuration": configuration,
    }
    identity_sha = runtime._hash(identity_manifest)
    manifest = {
        "schema_version": runtime.SCHEMA_VERSION,
        "stage": runtime.STAGE,
        "mode": runtime.MODE,
        "ticker": "QQQ",
        "created_at": "2026-01-01T14:00:00+00:00",
        "observation_not_before": "2026-01-01T14:00:00+00:00",
        "registration_reason": "Register a verified prospective metrics fixture.",
        "operator_id_sha256": OPERATOR_SHA,
        "prior_shadow": {
            "schema_version": runtime.SHADOW_SCHEMA_VERSION,
            "manifest_sha256": "8" * 64,
            "chain_tip_sha256": "9" * 64,
            "ledger_sha256": "c" * 64,
            "event_count": 1,
        },
        "upstream_qualification": {
            "historically_qualified_at_registration": True,
            "closed_observation_count": 40,
            "minimum_closed_observations": 30,
            "net_expectancy_r": 0.2,
            "source": "verified_local_shadow_chain",
            "independently_verified": False,
        },
        "strategy_version": STRATEGY_VERSION,
        "strategy_sha256": identity_sha,
        "strategy_identity": {
            "version": STRATEGY_VERSION,
            "sha256": identity_sha,
            "manifest": identity_manifest,
        },
        "configuration": configuration,
        "configuration_sha256": runtime._hash(configuration),
        "implementation_identity_sha256": identity_sha,
        "policy": policy,
        "policy_version": policy["policy_version"],
        "policy_sha256": runtime._hash(policy),
        "research_only": True,
        **{
            key: False
            for key in (
                "broker_connection",
                "credential_storage",
                "automated_execution",
                "system_order_authority",
                "evaluation_account_authorized",
                "live_trading_authorized",
                "backfill_allowed",
                "local_hash_chain_is_independently_immutable",
            )
        },
    }
    manifest["manifest_sha256"] = runtime._hash(manifest)
    manifest_dir = tmp_path / "paper" / "manifests"
    manifest_dir.mkdir(parents=True)
    manifest_path = manifest_dir / f"QQQ_{manifest['manifest_sha256']}.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    ledger_dir = tmp_path / "paper" / "ledgers"
    ledger_dir.mkdir()
    ledger_path = ledger_dir / f"{manifest['manifest_sha256']}.jsonl"
    rows = _events(manifest_sha=manifest["manifest_sha256"], stage=runtime.STAGE)
    ledger_path.write_text(
        "".join(
            json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )
    return manifest_path, ledger_path


def test_derives_only_replayed_reliability_metrics() -> None:
    result = derive_prospective_metrics(_events(), MANIFEST_SHA, STRATEGY_VERSION)
    win_r = 46.0 / 51.0
    loss_r = -33.5 / 50.5

    assert result["start_date"] == "2026-01-01"
    assert result["end_date"] == "2026-01-04"
    assert result["calendar_days"] == 3
    assert result["trading_sessions"] == 3
    assert result["trade_count"] == result["closed_trade_count"] == 2
    assert result["net_expectancy_r"] == pytest.approx((win_r + loss_r) / 2)
    assert result["profit_factor"] == pytest.approx(win_r / abs(loss_r))
    assert result["max_drawdown_r"] == pytest.approx(abs(loss_r))
    assert result["max_drawdown_pct"] is None
    assert result["risk_breach_count"] == 1
    assert result["outage_count"] == 1
    assert result["reconciliation_exception_count"] == 1
    assert result["ledger_agreement"] == 1.0
    assert result["max_pnl_concentration_pct"] == 100.0
    assert result["operator_agreement"] == result["operator_ack_coverage"] == 1.0
    assert result["cost_completeness"] == result["slippage_completeness"] == 1.0
    assert result["mean_signed_slippage_bps"] == pytest.approx(10.0)
    assert result["regime_breakdown"]["neutral"]["net_expectancy_r"] == pytest.approx(win_r)
    assert result["drill_passes"] == {"kill_switch": True, "outage_procedure": True}
    assert result["kill_switch_rehearsal_passed"] is True
    assert result["outage_procedure_passed"] is True
    assert result["prospective"] is result["strategy_frozen"] is True
    assert result["immutable_ledger"] is False
    assert result["independent_reviewer_approved"] is False
    for key in (
        "broker_connection",
        "credential_storage",
        "automated_execution",
        "system_order_authority",
        "evaluation_account_authorized",
        "live_trading_authorized",
    ):
        assert result[key] is False


def test_rejects_aggregates_unknown_rows_nonfinite_values_and_tampering() -> None:
    rows = _events()
    with pytest.raises(TypeError, match="not aggregates"):
        derive_prospective_metrics({"events": rows}, MANIFEST_SHA, STRATEGY_VERSION)

    unknown = [dict(row) for row in rows]
    unknown[1]["event_type"] = "aggregate"
    with pytest.raises(ValueError, match="unknown"):
        derive_prospective_metrics(unknown, MANIFEST_SHA, STRATEGY_VERSION)

    nonfinite = [dict(row) for row in rows]
    nonfinite[6]["price"] = float("inf")
    with pytest.raises(ValueError, match="non-finite"):
        derive_prospective_metrics(nonfinite, MANIFEST_SHA, STRATEGY_VERSION)

    tampered = [dict(row) for row in rows]
    tampered[6]["realized_r"] = 10.0
    with pytest.raises(ValueError, match="checksum"):
        derive_prospective_metrics(tampered, MANIFEST_SHA, STRATEGY_VERSION)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"slippage_bps": 0.0}, "slippage_bps mismatch"),
        ({"first_realized_r": 1.2}, "realized_r mismatch"),
    ],
)
def test_recomputes_signed_slippage_and_costed_realized_r(kwargs, message) -> None:
    with pytest.raises(ValueError, match=message):
        derive_prospective_metrics(_events(**kwargs), MANIFEST_SHA, STRATEGY_VERSION)


def test_path_loader_is_manifest_bound_and_fails_closed_on_tampering(tmp_path: Path) -> None:
    manifest_path, ledger_path = _write_manifest(tmp_path)
    result = load_and_derive_prospective_metrics(manifest_path)

    assert result["manifest_sha256"] in manifest_path.name
    assert result["ledger_sha256"] == hashlib.sha256(ledger_path.read_bytes()).hexdigest()
    assert result["manifest_path"] == str(manifest_path.resolve())
    assert result["ledger_path"] == str(ledger_path.resolve())

    ledger_path.write_text(
        ledger_path.read_text(encoding="utf-8").replace(
            f'"realized_r":{46.0 / 51.0}', '"realized_r":9.2'
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="checksum"):
        load_and_derive_prospective_metrics(manifest_path)
