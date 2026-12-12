"""Prospective validation must remain causal, tamper evident, and fail closed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.research import prospective_validation
from src.research.prospective_validation import (
    SCHEMA_VERSION_V1,
    SCHEMA_VERSION_V2,
    append_shadow_event,
    audit_prospective_ledgers,
    observe_registered_candidates,
    register_shadow_candidate,
    summarize_shadow_candidate,
    verify_shadow_ledger,
)
from src.research.reliability_evidence import canonical_sha256, strategy_identity
from src.research.reliability_gate import ReliabilityThresholds


AS_OF = "2026-10-20T18:00:00+00:00"  # 14:00 ET; October 20 session is incomplete.
FIRST_ELIGIBLE_OPEN = "2026-10-21T13:30:00+00:00"
FIRST_ELIGIBLE_CLOSE = "2026-10-21T20:00:00+00:00"


def _saved_backtest(
    root: Path,
    ticker: str = "QQQ",
    *,
    final_session: str = "2026-10-19",
    implementation_hashes_complete: bool = True,
) -> Path:
    source = root / "reports" / "backtests" / ticker / "inputs" / "bars.csv"
    source.parent.mkdir(parents=True, exist_ok=True)
    prior = "2026-10-16" if final_session != "2026-10-16" else "2026-10-15"
    source.write_text(
        "Date,Open,High,Low,Close,Volume\n"
        f"{prior},1,2,0.5,1.5,10\n"
        f"{final_session},1.5,2.5,1,2,12\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    implementation_hashes = {}
    for relative, body in (
        ("src/backtest/pattern_backtester.py", "# frozen pattern engine\n"),
        ("src/backtest/execution.py", "# frozen execution contract\n"),
    ):
        implementation_path = root / relative
        implementation_path.parent.mkdir(parents=True, exist_ok=True)
        implementation_path.write_text(body, encoding="utf-8")
        implementation_hashes[relative] = hashlib.sha256(
            implementation_path.read_bytes()
        ).hexdigest()
    payload = {
        "ticker": ticker,
        "asset_scope": "underlying_stock_etf_only",
        "methodology_version": "causal_execution_v2",
        "validation_status": "needs_more_evidence",
        "sample_size": 20,
        "input_snapshot": {
            "path": str(source),
            "sha256": digest,
            "index_timezone": "UTC",
            "data_hash_scheme": "canonical_v1",
        },
        "validation": {
            "methodology_version": "causal_execution_v2",
            "promotion_eligible": False,
            "data_hash": "d" * 64,
            "implementation_hashes": implementation_hashes,
            "implementation_hashes_complete": implementation_hashes_complete,
            "configuration": {
                "tickers": [ticker],
                "timeframes": ["1d"],
                "max_hold_bars": 20,
                "entry_rule": "next_open",
                "cost_bps_per_side": 10.0,
            },
        },
    }
    path = root / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _register(tmp_path: Path, **kwargs) -> dict:
    return register_shadow_candidate(
        "QQQ",
        _saved_backtest(tmp_path),
        selection_reason=(
            "Pilot the broad-market candidate while preserving every failed historical gate."
        ),
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
        _testing_registration_now=AS_OF,
        **kwargs,
    )


def _legacy_v1(tmp_path: Path) -> tuple[Path, Path, dict]:
    manifest = {
        "schema_version": SCHEMA_VERSION_V1,
        "stage": "prospective_shadow_candidate",
        "ticker": "QQQ",
        "created_at": AS_OF,
        "observation_not_before": AS_OF,
        "strategy_version": "causal_execution_v2:legacy",
        "historically_qualified_at_registration": False,
        "backfill_allowed": False,
        "research_only": True,
    }
    manifest["manifest_sha256"] = canonical_sha256(manifest)
    manifest_path = (
        tmp_path
        / "prospective"
        / "manifests"
        / f"QQQ_{manifest['manifest_sha256']}.json"
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    ledger_path = (
        tmp_path / "prospective" / "ledgers" / f"{manifest['manifest_sha256']}.jsonl"
    )
    append_shadow_event(
        manifest_path,
        {
            "event_id": f"registration:{manifest['manifest_sha256']}",
            "event_type": "registration",
            "ticker": "QQQ",
            "observed_at": AS_OF,
            "note": "Legacy registration retained only for audit compatibility.",
        },
        recorded_at=AS_OF,
        ledger_path=ledger_path,
    )
    return manifest_path, ledger_path, manifest


def _write_cache(root: Path, through: str = "2026-10-21") -> Path:
    days = ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22"]
    rows = [
        f"{day},{100 + index},{102 + index},{99 + index},{101 + index},{1000 + index}"
        for index, day in enumerate(days)
        if day <= through
    ]
    cache = root / "data" / "cache" / "ohlcv" / "QQQ_2y_1d.csv"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        "Date,Open,High,Low,Close,Volume\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    return cache


def _append_decision(
    manifest: Path,
    ledger: Path,
    *,
    trade_id: str = "trade-1",
    event_id: str = "decision:trade-1",
) -> dict:
    return append_shadow_event(
        manifest,
        {
            "event_id": event_id,
            "event_type": "decision",
            "ticker": "QQQ",
            "observed_at": FIRST_ELIGIBLE_CLOSE,
            "trade_id": trade_id,
            "direction": "long",
            "entry_assumption": 100.0,
            "invalidation": 95.0,
            "target": 110.0,
        },
        recorded_at=FIRST_ELIGIBLE_CLOSE,
        ledger_path=ledger,
    )


def _linked_trade_event(
    *,
    event_id: str,
    event_type: str,
    trade_id: str,
    parent: dict,
    observed_at: str,
    **extra,
) -> dict:
    return {
        "event_id": event_id,
        "event_type": event_type,
        "ticker": "QQQ",
        "observed_at": observed_at,
        "trade_id": trade_id,
        "parent_event_id": parent["event_id"],
        "parent_event_sha256": parent["event_sha256"],
        **extra,
    }


def test_v2_freezes_shared_canonical_identity_and_complete_policy(tmp_path):
    saved_path = _saved_backtest(tmp_path)
    saved = json.loads(saved_path.read_text())
    expected_version, expected_digest, expected_manifest = strategy_identity(saved)
    result = register_shadow_candidate(
        "QQQ",
        saved_path,
        selection_reason="Freeze a canonical candidate for prospective research observation.",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
        _testing_registration_now=AS_OF,
    )
    manifest = result["manifest"]
    assert manifest["schema_version"] == SCHEMA_VERSION_V2
    assert manifest["strategy_identity"] == {
        "version": expected_version,
        "sha256": expected_digest,
        "manifest": expected_manifest,
    }
    assert manifest["strategy_version"] == expected_version
    assert expected_manifest["implementation_hashes_complete"] is True
    policy = manifest["shadow_acceptance_policy"]
    thresholds = ReliabilityThresholds()
    assert manifest["shadow_acceptance_policy_sha256"] == canonical_sha256(policy)
    assert policy["acceptance_gates"] == {
        "min_calendar_days": thresholds.min_shadow_calendar_days,
        "min_trading_sessions": thresholds.min_shadow_trading_sessions,
        "min_closed_observations": thresholds.min_shadow_observations,
        "net_expectancy_r": {"operator": ">", "value": 0.0},
        "max_drawdown_pct": thresholds.max_shadow_drawdown_pct,
        "min_profit_factor": thresholds.min_shadow_profit_factor,
        "max_degradation_vs_holdout_pct": thresholds.max_shadow_degradation_pct,
        "min_operational_completeness": thresholds.min_shadow_operational_completeness,
        "calibration_required": True,
        "override_count": 0,
    }
    assert policy["execution"]["entry_rule"] == "next_open"
    assert policy["execution"]["base_cost_bps_per_side"] == 10.0
    assert policy["registration"]["backfill_allowed"] is False
    assert policy["outage_policy"]["imputation_allowed"] is False
    assert policy["no_signal_policy"]["synthetic_trade_forbidden"] is True
    assert policy["regime_policy"]["required_regimes"] == list(
        thresholds.required_regimes
    )


def test_registration_freezes_exact_session_boundary_and_starts_without_backfill(tmp_path):
    result = _register(tmp_path)
    manifest = result["manifest"]
    assert manifest["status"] == "registered_but_historical_gates_failed"
    assert manifest["historically_qualified_at_registration"] is False
    assert manifest["backfill_allowed"] is False
    assert manifest["last_fully_completed_baseline_session"] == "2026-10-19"
    assert manifest["source_backtest"]["sealed_input"]["final_session"] == "2026-10-19"
    assert manifest["first_eligible_session"] == {
        "session_date": "2026-10-21",
        "opens_at": FIRST_ELIGIBLE_OPEN,
        "eligibility_rule": "regular_session_open_strictly_after_registration",
    }
    assert manifest["observation_not_before"] == FIRST_ELIGIBLE_OPEN
    assert manifest["source_backtest"]["sealed_input"]["path_scope"] == "sealed_ticker_input"
    assert "/" not in str(manifest["source_backtest"]["sealed_input"])
    assert result["summary"]["event_count"] == 1
    assert result["summary"]["decision_count"] == 0
    assert result["summary"]["reliability_contract"]["immutable_ledger"] is False


@pytest.mark.parametrize(
    ("final_session", "classification"),
    [("2026-10-16", "stale"), ("2026-10-20", "partial/future")],
)
def test_stale_or_partial_baseline_is_rejected(tmp_path, final_session, classification):
    path = _saved_backtest(tmp_path, final_session=final_session)
    with pytest.raises(ValueError, match=classification):
        register_shadow_candidate(
            "QQQ",
            path,
            selection_reason="Reject any baseline that is stale or includes a partial daily bar.",
            root=tmp_path,
            prospective_root=tmp_path / "prospective",
            _testing_registration_now=AS_OF,
        )


def test_incomplete_implementation_hashes_are_rejected(tmp_path):
    path = _saved_backtest(tmp_path, implementation_hashes_complete=False)
    with pytest.raises(ValueError, match="implementation hashes"):
        register_shadow_candidate(
            "QQQ",
            path,
            selection_reason="Reject strategies whose implementation identity is not complete.",
            root=tmp_path,
            prospective_root=tmp_path / "prospective",
            _testing_registration_now=AS_OF,
        )


def test_registration_rejects_implementation_bytes_that_do_not_match_manifest(tmp_path):
    path = _saved_backtest(tmp_path)
    (tmp_path / "src/backtest/execution.py").write_text(
        "# changed after historical artifact\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="implementation_source_drift"):
        register_shadow_candidate(
            "QQQ",
            path,
            selection_reason="Reject an artifact whose frozen source hashes no longer match code.",
            root=tmp_path,
            prospective_root=tmp_path / "prospective",
            _testing_registration_now=AS_OF,
        )


def test_backdated_or_future_observation_is_rejected(tmp_path):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    base = {
        "event_id": "one",
        "event_type": "abstain",
        "ticker": "QQQ",
        "reason": "No qualified edge",
    }
    with pytest.raises(ValueError, match="backdated"):
        append_shadow_event(
            manifest,
            {**base, "observed_at": "2026-10-20T20:00:00+00:00"},
            recorded_at=FIRST_ELIGIBLE_CLOSE,
            ledger_path=ledger,
        )
    with pytest.raises(ValueError, match="later"):
        append_shadow_event(
            manifest,
            {**base, "observed_at": "2026-10-22T20:00:00+00:00"},
            recorded_at=FIRST_ELIGIBLE_CLOSE,
            ledger_path=ledger,
        )


def test_hash_chain_retry_is_idempotent_and_detects_tampering(tmp_path):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    event = {
        "event_id": "abstain:2026-10-21",
        "event_type": "abstain",
        "ticker": "QQQ",
        "observed_at": FIRST_ELIGIBLE_CLOSE,
        "reason": "Historical confidence interval crosses zero",
    }
    first = append_shadow_event(
        manifest,
        event,
        recorded_at=FIRST_ELIGIBLE_CLOSE,
        ledger_path=ledger,
    )
    second = append_shadow_event(
        manifest,
        event,
        recorded_at="2026-10-21T21:00:00+00:00",
        ledger_path=ledger,
    )
    assert first == second
    assert verify_shadow_ledger(manifest, ledger_path=ledger)["event_count"] == 2
    ledger.write_text(ledger.read_text().replace("crosses zero", "is excellent"))
    check = verify_shadow_ledger(manifest, ledger_path=ledger)
    assert check["valid"] is False
    assert "checksum mismatch" in check["error"]


def test_decision_geometry_and_exit_value_are_validated(tmp_path):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    bad = {
        "event_id": "decision:bad",
        "event_type": "decision",
        "ticker": "QQQ",
        "observed_at": FIRST_ELIGIBLE_CLOSE,
        "direction": "long",
        "entry_assumption": 100,
        "invalidation": 110,
        "target": 90,
    }
    with pytest.raises(ValueError, match="geometry"):
        append_shadow_event(
            manifest,
            bad,
            recorded_at=FIRST_ELIGIBLE_CLOSE,
            ledger_path=ledger,
        )
    with pytest.raises(ValueError, match="realized_r"):
        append_shadow_event(
            manifest,
            {
                "event_id": "exit:bad",
                "event_type": "exit",
                "ticker": "QQQ",
                "observed_at": FIRST_ELIGIBLE_CLOSE,
            },
            recorded_at=FIRST_ELIGIBLE_CLOSE,
            ledger_path=ledger,
        )


@pytest.mark.parametrize("event_type", ["entry", "mark", "exit"])
def test_v2_trade_lifecycle_rejects_orphan_events(tmp_path, event_type):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    event = {
        "event_id": f"{event_type}:orphan",
        "event_type": event_type,
        "ticker": "QQQ",
        "observed_at": FIRST_ELIGIBLE_CLOSE,
        "trade_id": "orphan-trade",
        "parent_event_id": "decision:missing",
        "parent_event_sha256": "0" * 64,
    }
    if event_type == "exit":
        event["realized_r"] = 999.0

    with pytest.raises(ValueError, match=f"orphan {event_type}"):
        append_shadow_event(
            manifest,
            event,
            recorded_at=FIRST_ELIGIBLE_CLOSE,
            ledger_path=ledger,
        )
    summary = summarize_shadow_candidate(manifest, ledger_path=ledger)
    assert summary["event_count"] == 1
    assert summary["closed_observation_count"] == 0
    assert summary["net_expectancy_r"] is None


def test_v2_trade_lifecycle_enforces_parent_identity_and_transitions(tmp_path):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    decision = _append_decision(manifest, ledger)

    with pytest.raises(ValueError, match="duplicate decision"):
        _append_decision(
            manifest,
            ledger,
            event_id="decision:trade-1:duplicate",
        )

    with pytest.raises(ValueError, match="exit without entry"):
        append_shadow_event(
            manifest,
            _linked_trade_event(
                event_id="exit:before-entry",
                event_type="exit",
                trade_id="trade-1",
                parent=decision,
                observed_at="2026-10-22T13:30:00+00:00",
                realized_r=1.0,
            ),
            recorded_at="2026-10-22T13:30:00+00:00",
            ledger_path=ledger,
        )

    with pytest.raises(ValueError, match="trade_id mismatch"):
        append_shadow_event(
            manifest,
            _linked_trade_event(
                event_id="entry:wrong-trade",
                event_type="entry",
                trade_id="trade-2",
                parent=decision,
                observed_at="2026-10-22T13:30:00+00:00",
            ),
            recorded_at="2026-10-22T13:30:00+00:00",
            ledger_path=ledger,
        )

    wrong_id = _linked_trade_event(
        event_id="entry:wrong-parent-id",
        event_type="entry",
        trade_id="trade-1",
        parent=decision,
        observed_at="2026-10-22T13:30:00+00:00",
    )
    wrong_id["parent_event_id"] = "decision:unknown"
    with pytest.raises(ValueError, match="parent event id mismatch"):
        append_shadow_event(
            manifest,
            wrong_id,
            recorded_at="2026-10-22T13:30:00+00:00",
            ledger_path=ledger,
        )

    wrong_hash = _linked_trade_event(
        event_id="entry:wrong-parent-hash",
        event_type="entry",
        trade_id="trade-1",
        parent=decision,
        observed_at="2026-10-22T13:30:00+00:00",
    )
    wrong_hash["parent_event_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="parent event hash mismatch"):
        append_shadow_event(
            manifest,
            wrong_hash,
            recorded_at="2026-10-22T13:30:00+00:00",
            ledger_path=ledger,
        )

    entry = append_shadow_event(
        manifest,
        _linked_trade_event(
            event_id="entry:trade-1",
            event_type="entry",
            trade_id="trade-1",
            parent=decision,
            observed_at="2026-10-22T13:30:00+00:00",
        ),
        recorded_at="2026-10-22T13:30:00+00:00",
        ledger_path=ledger,
    )
    with pytest.raises(ValueError, match="duplicate entry"):
        append_shadow_event(
            manifest,
            _linked_trade_event(
                event_id="entry:trade-1:duplicate",
                event_type="entry",
                trade_id="trade-1",
                parent=entry,
                observed_at="2026-10-22T14:00:00+00:00",
            ),
            recorded_at="2026-10-22T14:00:00+00:00",
            ledger_path=ledger,
        )

    mark = append_shadow_event(
        manifest,
        _linked_trade_event(
            event_id="mark:trade-1",
            event_type="mark",
            trade_id="trade-1",
            parent=entry,
            observed_at="2026-10-22T20:00:00+00:00",
        ),
        recorded_at="2026-10-22T20:00:00+00:00",
        ledger_path=ledger,
    )
    exit_event = append_shadow_event(
        manifest,
        _linked_trade_event(
            event_id="exit:trade-1",
            event_type="exit",
            trade_id="trade-1",
            parent=mark,
            observed_at="2026-10-23T20:00:00+00:00",
            realized_r=1.25,
        ),
        recorded_at="2026-10-23T20:00:00+00:00",
        ledger_path=ledger,
    )
    with pytest.raises(ValueError, match="duplicate exit"):
        append_shadow_event(
            manifest,
            _linked_trade_event(
                event_id="exit:trade-1:duplicate",
                event_type="exit",
                trade_id="trade-1",
                parent=exit_event,
                observed_at="2026-10-26T20:00:00+00:00",
                realized_r=1.25,
            ),
            recorded_at="2026-10-26T20:00:00+00:00",
            ledger_path=ledger,
        )
    with pytest.raises(ValueError, match="event after exit"):
        append_shadow_event(
            manifest,
            _linked_trade_event(
                event_id="mark:trade-1:late",
                event_type="mark",
                trade_id="trade-1",
                parent=exit_event,
                observed_at="2026-10-26T20:00:00+00:00",
            ),
            recorded_at="2026-10-26T20:00:00+00:00",
            ledger_path=ledger,
        )

    summary = summarize_shadow_candidate(manifest, ledger_path=ledger)
    assert summary["verification"]["valid"] is True
    assert summary["decision_count"] == 1
    assert summary["closed_observation_count"] == 1
    assert summary["net_expectancy_r"] == 1.25


def test_full_chain_verifier_rejects_rehashed_orphan_exit(tmp_path):
    result = _register(tmp_path)
    manifest = result["manifest"]
    manifest_path = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    registration = json.loads(ledger.read_text().strip())
    orphan = {
        "event_id": "exit:forged-orphan",
        "event_type": "exit",
        "ticker": "QQQ",
        "observed_at": FIRST_ELIGIBLE_CLOSE,
        "recorded_at": FIRST_ELIGIBLE_CLOSE,
        "manifest_sha256": manifest["manifest_sha256"],
        "strategy_version": manifest["strategy_version"],
        "research_only": True,
        "trade_id": "forged-orphan",
        "parent_event_id": "decision:missing",
        "parent_event_sha256": "0" * 64,
        "realized_r": 999.0,
        "sequence": 2,
        "previous_event_sha256": registration["event_sha256"],
    }
    orphan["event_sha256"] = canonical_sha256(orphan)
    with ledger.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(orphan, sort_keys=True, separators=(",", ":")) + "\n")

    verification = verify_shadow_ledger(manifest_path, ledger_path=ledger)
    assert verification["valid"] is False
    assert "orphan exit" in verification["error"]


def test_summary_never_claims_independent_immutability_or_authority(tmp_path):
    result = _register(tmp_path)
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["verification"]["tamper_evident"] is True
    assert summary["verification"]["immutable_ledger"] is False
    assert summary["evaluation_account_authorized"] is False
    assert summary["live_trading_authorized"] is False
    audit = audit_prospective_ledgers(prospective_root=tmp_path / "prospective")
    assert audit["status"] == "valid_local_chains"
    assert audit["manifest_count"] == audit["valid_chain_count"] == 1
    assert audit["active_v2_count"] == 1


def test_snapshot_path_and_checksum_are_enforced(tmp_path):
    path = _saved_backtest(tmp_path)
    payload = json.loads(path.read_text())
    payload["input_snapshot"]["sha256"] = "0" * 64
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="checksum mismatch"):
        register_shadow_candidate(
            "QQQ",
            path,
            selection_reason="Documented candidate selection for prospective observation only.",
            root=tmp_path,
            prospective_root=tmp_path / "prospective",
            _testing_registration_now=AS_OF,
        )


def test_v1_remains_auditable_but_observer_skips_it(tmp_path):
    manifest, ledger, _ = _legacy_v1(tmp_path)
    check = verify_shadow_ledger(manifest, ledger_path=ledger)
    assert check["valid"] is True
    assert check["schema_version"] == SCHEMA_VERSION_V1
    cycle = observe_registered_candidates(
        recorded_at="2026-10-21T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert cycle["abstentions_recorded"] == 0
    assert cycle["rows"][0]["status"] == "legacy_v1_audit_only"
    audit = audit_prospective_ledgers(prospective_root=tmp_path / "prospective")
    assert audit["valid_chain_count"] == 1
    assert audit["v1_audit_only_count"] == 1
    assert audit["active_v2_count"] == 0


def test_v2_supersedes_v1_without_modifying_legacy_files(tmp_path):
    legacy_manifest_path, legacy_ledger_path, legacy = _legacy_v1(tmp_path)
    manifest_before = legacy_manifest_path.read_bytes()
    ledger_before = legacy_ledger_path.read_bytes()
    result = _register(
        tmp_path,
        supersedes_manifest_sha256=legacy["manifest_sha256"],
        supersession_reason=(
            "Replace v1 with canonical identity, frozen policy, and exact session boundaries."
        ),
    )
    assert result["manifest"]["supersedes_manifest_sha256"] == legacy["manifest_sha256"]
    assert legacy_manifest_path.read_bytes() == manifest_before
    assert legacy_ledger_path.read_bytes() == ledger_before
    audit = audit_prospective_ledgers(prospective_root=tmp_path / "prospective")
    lifecycle = {row["manifest_sha256"]: row["lifecycle_status"] for row in audit["candidates"]}
    assert lifecycle[legacy["manifest_sha256"]] == "superseded"
    assert lifecycle[result["manifest"]["manifest_sha256"]] == "active_v2"


def test_observer_never_uses_registration_day_and_retry_is_idempotent(tmp_path):
    result = _register(tmp_path)
    _write_cache(tmp_path, through="2026-10-20")
    registration_day = observe_registered_candidates(
        recorded_at="2026-10-20T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert registration_day["abstentions_recorded"] == 0
    assert registration_day["rows"][0]["status"] == "waiting_for_first_eligible_session"
    assert registration_day["rows"][0]["latest_completed_session"] == "2026-10-20"

    _write_cache(tmp_path, through="2026-10-21")
    first_eligible = observe_registered_candidates(
        recorded_at="2026-10-21T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert first_eligible["abstentions_recorded"] == 1
    assert first_eligible["rows"][0]["latest_completed_bar"] == "2026-10-21"
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["abstention_count"] == 1
    assert summary["closed_observation_count"] == 0

    repeat = observe_registered_candidates(
        recorded_at="2026-10-21T22:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert repeat["abstentions_recorded"] == 0
    assert repeat["rows"][0]["status"] == "already_recorded"


def test_observer_requires_exact_latest_completed_source_session(tmp_path):
    result = _register(tmp_path)
    _write_cache(tmp_path, through="2026-10-20")
    cycle = observe_registered_candidates(
        recorded_at="2026-10-21T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert cycle["abstentions_recorded"] == 0
    assert cycle["outages_recorded"] == 1
    assert cycle["status"] == "needs_review"
    assert cycle["rows"][0]["ticker"] == "QQQ"
    assert cycle["rows"][0]["status"] == "outage_recorded"
    assert cycle["rows"][0]["expected_completed_session"] == "2026-10-21"
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["outage_count"] == 1
    assert summary["signal_evaluated_count"] == 0
    assert summary["operational_coverage"] == {
        "first_eligible_session": "2026-10-21",
        "through_session": "2026-10-21",
        "scheduled_session_count": 1,
        "recorded_session_count": 1,
        "successful_observation_session_count": 0,
        "outage_session_count": 1,
        "missing_session_count": 0,
        "missing_sessions": [],
        "operational_completeness": 0.0,
    }


def test_outage_is_idempotent_and_cannot_be_reclassified_after_cache_arrives(tmp_path):
    result = _register(tmp_path)
    _write_cache(tmp_path, through="2026-10-20")
    first = observe_registered_candidates(
        recorded_at="2026-10-21T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert first["outages_recorded"] == 1

    _write_cache(tmp_path, through="2026-10-21")
    retry = observe_registered_candidates(
        recorded_at="2026-10-21T22:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert retry["outages_recorded"] == 0
    assert retry["abstentions_recorded"] == 0
    assert retry["rows"][0]["status"] == "already_recorded"
    assert retry["rows"][0]["recorded_event_type"] == "outage"
    assert retry["status"] == "needs_review"
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["event_count"] == 2
    assert summary["outage_count"] == 1
    assert summary["abstention_count"] == 0


def test_late_observer_memorializes_prior_session_gaps_without_backfill(tmp_path):
    result = _register(tmp_path)
    _write_cache(tmp_path, through="2026-10-22")
    cycle = observe_registered_candidates(
        recorded_at="2026-10-22T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )
    assert cycle["status"] == "needs_review"
    assert cycle["abstentions_recorded"] == 1
    assert cycle["rows"][0]["prior_unrecorded_sessions"] == ["2026-10-21"]
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["operational_coverage"] == {
        "first_eligible_session": "2026-10-21",
        "through_session": "2026-10-22",
        "scheduled_session_count": 2,
        "recorded_session_count": 1,
        "successful_observation_session_count": 1,
        "outage_session_count": 0,
        "missing_session_count": 1,
        "missing_sessions": ["2026-10-21"],
        "operational_completeness": 0.5,
    }
    ledger_rows = [
        json.loads(line)
        for line in Path(result["ledger_path"]).read_text().splitlines()
    ]
    observation = ledger_rows[-1]
    assert observation["signal_evaluated"] is False
    assert observation["no_signal_claimed"] is False
    assert observation["observation_classification"] == (
        "gate_blocked_not_signal_evaluated"
    )


def test_explicit_session_observation_cannot_be_duplicated_or_backfilled(tmp_path):
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    append_shadow_event(
        manifest,
        {
            "event_id": "session:2026-10-22",
            "event_type": "abstain",
            "ticker": "QQQ",
            "observed_at": "2026-10-22T20:00:00+00:00",
            "session_date": "2026-10-22",
            "reason": "No qualified edge was available at the scheduled observation.",
        },
        recorded_at="2026-10-22T21:00:00+00:00",
        ledger_path=ledger,
    )
    with pytest.raises(ValueError, match="duplicate observation session"):
        append_shadow_event(
            manifest,
            {
                "event_id": "outage:2026-10-22",
                "event_type": "outage",
                "ticker": "QQQ",
                "observed_at": "2026-10-22T20:00:00+00:00",
                "session_date": "2026-10-22",
                "reason": "A later cache arrival cannot replace the recorded classification.",
            },
            recorded_at="2026-10-22T22:00:00+00:00",
            ledger_path=ledger,
        )
    with pytest.raises(ValueError, match="backfill"):
        append_shadow_event(
            manifest,
            {
                "event_id": "session:2026-10-21",
                "event_type": "abstain",
                "ticker": "QQQ",
                "observed_at": FIRST_ELIGIBLE_CLOSE,
                "session_date": "2026-10-21",
                "reason": "An earlier missing observation cannot be inserted retroactively.",
            },
            recorded_at="2026-10-22T22:00:00+00:00",
            ledger_path=ledger,
        )
    assert summarize_shadow_candidate(manifest, ledger_path=ledger)["event_count"] == 2


def test_observer_halts_before_writing_when_strategy_source_drifts(tmp_path):
    result = _register(tmp_path)
    _write_cache(tmp_path, through="2026-10-21")
    (tmp_path / "src/backtest/pattern_backtester.py").write_text(
        "# changed strategy implementation\n",
        encoding="utf-8",
    )

    cycle = observe_registered_candidates(
        recorded_at="2026-10-21T21:00:00+00:00",
        root=tmp_path,
        prospective_root=tmp_path / "prospective",
    )

    assert cycle["abstentions_recorded"] == 0
    assert cycle["rows"][0]["status"] == "strategy_identity_drift"
    assert cycle["rows"][0]["issues"] == [
        "implementation_source_drift:src/backtest/pattern_backtester.py"
    ]
    summary = summarize_shadow_candidate(
        Path(result["manifest_path"]),
        ledger_path=Path(result["ledger_path"]),
    )
    assert summary["event_count"] == 1


def test_manifest_publication_is_atomic_on_directory_fsync_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "manifest.json"
    real_fsync = prospective_validation.os.fsync
    calls = 0

    def fail_second_fsync(descriptor: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected publication failure")
        real_fsync(descriptor)

    monkeypatch.setattr(prospective_validation.os, "fsync", fail_second_fsync)
    with pytest.raises(OSError, match="injected publication failure"):
        prospective_validation._write_once(destination, {"safe": True})
    assert not destination.exists()
    assert not list(tmp_path.glob(".manifest.json.*.tmp"))


def test_writers_reject_symlinked_intermediate_directories(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    linked_parent = tmp_path / "linked-parent"
    linked_parent.symlink_to(outside, target_is_directory=True)

    with pytest.raises(OSError):
        prospective_validation._write_once(
            linked_parent / "escaped-manifest.json", {"safe": True}
        )
    assert not (outside / "escaped-manifest.json").exists()

    result = _register(tmp_path / "registration")
    with pytest.raises(OSError):
        append_shadow_event(
            Path(result["manifest_path"]),
            {
                "event_id": "session:2026-10-21",
                "event_type": "abstain",
                "ticker": "QQQ",
                "observed_at": FIRST_ELIGIBLE_CLOSE,
                "session_date": "2026-10-21",
                "reason": "No qualified edge was available at the scheduled observation.",
            },
            recorded_at="2026-10-21T21:00:00+00:00",
            ledger_path=linked_parent / "escaped-ledger.jsonl",
        )
    assert not (outside / "escaped-ledger.jsonl").exists()


def test_existing_ledger_partial_append_is_rolled_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _register(tmp_path)
    manifest = Path(result["manifest_path"])
    ledger = Path(result["ledger_path"])
    assert not list(ledger.parent.glob("*.lock"))
    original = ledger.read_bytes()
    real_write = prospective_validation.os.write
    calls = 0

    def partial_then_fail(descriptor: int, payload) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(descriptor, payload[:10])
        raise OSError("injected short append failure")

    monkeypatch.setattr(prospective_validation.os, "write", partial_then_fail)
    with pytest.raises(OSError, match="injected short append failure"):
        append_shadow_event(
            manifest,
            {
                "event_id": "session:2026-10-21",
                "event_type": "abstain",
                "ticker": "QQQ",
                "observed_at": FIRST_ELIGIBLE_CLOSE,
                "session_date": "2026-10-21",
                "reason": "No qualified edge was available at the scheduled observation.",
            },
            recorded_at="2026-10-21T21:00:00+00:00",
            ledger_path=ledger,
        )
    assert ledger.read_bytes() == original
    assert verify_shadow_ledger(manifest, ledger_path=ledger)["valid"] is True
