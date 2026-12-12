"""Focused tests for the saved-backtest reliability evidence builder."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from src.backtest.execution import METHOD_VERSION, data_fingerprint
from src.research.reliability_evidence import (
    build_reliability_evidence,
    build_reliability_evidence_from_files,
    build_verified_reliability_result,
    canonical_sha256,
    strategy_identity,
    verify_reliability_receipt,
)
from src.research.reliability_gate import STATUS_NOT_READY, evaluate_reliability


AS_OF = "2025-07-01"


def _frame(rows: int = 120) -> pd.DataFrame:
    index = pd.date_range("2024-01-02", periods=rows, freq="B", tz="UTC")
    base = pd.Series(range(rows), dtype=float).to_numpy() / 10 + 100
    return pd.DataFrame(
        {
            "Open": base,
            "High": base + 1,
            "Low": base - 1,
            "Close": base + 0.25,
            "Volume": [1_000_000 + i for i in range(rows)],
        },
        index=index,
    )


def _saved_backtest(frame: pd.DataFrame) -> dict:
    def window(start: int, end: int, n: int, expectancy: float) -> dict:
        return {
            "start": frame.index[start].isoformat(),
            "end": frame.index[end].isoformat(),
            "sample_size": n,
            "expectancy_r": expectancy,
            "expectancy_ci95": [expectancy - 0.04, expectancy + 0.04],
            "closed_trade_drawdown_pct": -8.0,
        }

    return {
        "ticker": "TEST",
        "methodology_version": METHOD_VERSION,
        "asset_scope": "underlying_stock_etf_only",
        "max_drawdown": -12.5,
        "validation": {
            "methodology_version": METHOD_VERSION,
            "checks": {
                "next_open_entry": True,
                "nonoverlapping_positions": True,
                "short_costs_complete": False,
            },
            "windows": {
                "development": window(0, 29, 90, 0.20),
                "validation": window(35, 64, 60, 0.16),
                "holdout": window(70, 119, 45, 0.12),
            },
            "purge_bars": 5,
            "cost_sensitivity": [
                {"cost_bps_per_side": 0.0, "expectancy_r": 0.18},
                {"cost_bps_per_side": 10.0, "expectancy_r": 0.15},
                {"cost_bps_per_side": 30.0, "expectancy_r": 0.08},
            ],
            "data_hash": data_fingerprint(frame),
            "configuration": {
                "tickers": ["TEST"],
                "timeframes": ["1d"],
                "period": "1y",
                "lookback_bars": 30,
                "max_hold_bars": 5,
                "entry_rule": "next_open",
                "cost_bps_per_side": 10.0,
                "allow_overlapping_trades": False,
            },
        },
    }


def _write_saved_backtest(tmp_path: Path, source: dict, frame: pd.DataFrame) -> tuple[Path, Path, Path]:
    input_root = tmp_path / "inputs"
    input_root.mkdir(exist_ok=True)
    snapshot_path = input_root / "sealed.csv"
    snapshot_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    snapshot_path.write_bytes(snapshot_bytes)
    source["input_snapshot"] = {
        "path": str(snapshot_path),
        "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
    }
    artifact_path = tmp_path / "strategy_backtests.json"
    artifact_path.write_text(json.dumps(source, indent=2), encoding="utf-8")
    return artifact_path, input_root, snapshot_path


def test_canonical_hash_is_order_independent_and_rejects_nonfinite() -> None:
    assert canonical_sha256({"b": 2, "a": [1, 3]}) == canonical_sha256(
        {"a": [1, 3], "b": 2}
    )
    with pytest.raises(ValueError, match="non-finite"):
        canonical_sha256({"bad": float("nan")})


def test_strategy_identity_tracks_rules_not_results_or_market_data() -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    version, digest, manifest = strategy_identity(source)

    changed_result = copy.deepcopy(source)
    changed_result["max_drawdown"] = -99
    changed_result["validation"]["data_hash"] = "f" * 64
    assert strategy_identity(changed_result) == (version, digest, manifest)

    changed_rule = copy.deepcopy(source)
    changed_rule["validation"]["configuration"]["max_hold_bars"] = 8
    next_version, next_digest, _ = strategy_identity(changed_rule)
    assert next_version != version
    assert next_digest != digest
    assert version == f"{METHOD_VERSION}:{digest}"
    assert manifest["implementation_hashes_complete"] is False

    with_source_hash = copy.deepcopy(source)
    with_source_hash["validation"]["implementation_hashes"] = {
        "execution.py": "a" * 64,
    }
    implementation_version, _, implementation_manifest = strategy_identity(with_source_hash)
    assert implementation_version != version
    assert implementation_manifest["implementation_hashes"] == {"execution.py": "a" * 64}
    assert implementation_manifest["implementation_hashes_complete"] is False

    with_source_hash["validation"]["implementation_hashes_complete"] = True
    complete_version, _, complete_manifest = strategy_identity(with_source_hash)
    assert complete_manifest["implementation_hashes_complete"] is True

    changed_source_code = copy.deepcopy(with_source_hash)
    changed_source_code["validation"]["implementation_hashes"]["execution.py"] = "b" * 64
    changed_code_version, _, _ = strategy_identity(changed_source_code)
    assert changed_code_version != complete_version

    missing_version, _, _ = strategy_identity({})
    assert missing_version == ""


def test_builder_is_deterministic_does_not_mutate_and_lists_missing_evidence() -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    original = copy.deepcopy(source)

    first = build_reliability_evidence(source, as_of=AS_OF)
    second = build_reliability_evidence(source, as_of=AS_OF)

    assert source == original
    assert first == second
    assert first["packet_sha256"] == second["packet_sha256"]
    assert first["builder"]["trusted_as_of"] == AS_OF
    assert first["builder"]["source_frame_verified"] is False
    assert "partitions.development.data_sha256" in first["missing_evidence"]
    assert "methodology.preregistered_at" in first["missing_evidence"]
    assert "regimes.bull.r_denominated_results" in first["missing_evidence"]
    assert "shadow_trading.ledger_sha256" in first["missing_evidence"]
    assert "paper_trading.independent_reviewer_approved" in first["missing_evidence"]


def test_verified_source_frame_adds_real_indices_and_unique_partition_hashes() -> None:
    frame = _frame()
    packet = build_reliability_evidence(
        _saved_backtest(frame),
        as_of=AS_OF,
        source_frame=frame,
    )

    assert packet["builder"]["source_frame_verified"] is True
    assert packet["methodology"]["no_future_leakage"] is True
    assert packet["partitions"]["development"]["start_bar_index"] == 0
    assert packet["partitions"]["development"]["end_bar_index"] == 29
    assert packet["partitions"]["validation"]["start_bar_index"] == 35
    assert packet["partitions"]["holdout"]["end_bar_index"] == 119
    hashes = [packet["partitions"][name]["data_sha256"] for name in ("development", "validation", "holdout")]
    assert all(len(value) == 64 for value in hashes)
    assert len(set(hashes)) == 3
    assert not any(field.endswith("data_sha256") for field in packet["missing_evidence"])
    assert packet["costs"]["stress_slippage_bps_per_side"] == 30.0
    assert packet["costs"]["stress_net_expectancy_r"] == 0.08
    assert packet["costs"]["short_costs_complete"] is False

    # Reproducible historical inputs still cannot manufacture preregistration,
    # an untouched holdout, regimes, stability, or prospective ledgers.
    result = evaluate_reliability(packet, as_of=AS_OF)
    assert result["status"] == STATUS_NOT_READY
    assert "methodology_integrity" in result["failed_gates"]
    assert "short_cost_completeness" in result["failed_gates"]
    assert packet["methodology"]["rules_frozen_before_holdout"] is False
    assert packet["methodology"]["independent_holdout"] is False
    assert packet["methodology"]["experiment_id"] is None


def test_builder_propagates_explicit_short_cost_completeness() -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    source["validation"]["checks"]["short_costs_complete"] = True

    packet = build_reliability_evidence(source, as_of=AS_OF, source_frame=frame)
    result = evaluate_reliability(packet, as_of=AS_OF)

    assert packet["costs"]["short_costs_complete"] is True
    assert result["gates"]["short_cost_completeness"]["passed"] is True


def test_frame_mismatch_fails_closed_without_partial_partition_hashes() -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    changed = frame.copy()
    changed.iloc[-1, changed.columns.get_loc("Close")] += 0.25

    packet = build_reliability_evidence(source, as_of=AS_OF, source_frame=changed)

    assert packet["builder"]["source_frame_verified"] is False
    assert packet["builder"]["frame_issues"] == ["source_frame_fingerprint_mismatch"]
    assert all(
        packet["partitions"][name]["start_bar_index"] is None
        and packet["partitions"][name]["data_sha256"] is None
        for name in ("development", "validation", "holdout")
    )
    assert packet["methodology"]["no_future_leakage"] is False


def test_builder_requires_caller_supplied_trusted_as_of() -> None:
    with pytest.raises(ValueError, match="as_of"):
        build_reliability_evidence({}, as_of=None)
    with pytest.raises(ValueError, match="as_of"):
        build_reliability_evidence({}, as_of="not-a-date")


def test_unverified_extension_is_ignored_and_unrelated_reports_are_not_converted() -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    source["reliability_evidence"] = {
        "methodology": {
            "strategy_version": "some-other-strategy",
            "rules_frozen_before_holdout": True,
            "independent_holdout": True,
            "experiment_id": "cannot-cross-bind",
        },
        "regimes": {
            "results": [{"regime": "bull", "sample_size": 999, "net_expectancy_r": 9.0}]
        },
        "stability": {"score": 1.0, "positive_windows": 99, "total_windows": 99},
    }

    packet = build_reliability_evidence(source, as_of=AS_OF, source_frame=frame)

    assert packet["builder"]["unverified_extension_present_and_ignored"] is True
    assert packet["methodology"]["experiment_id"] is None
    assert packet["regimes"] == {}
    assert packet["stability"] == {}
    assert "different forward-return study" in (
        packet["builder"]["excluded_source_contracts"]["validation_lab_walk_forward"]
    )
    assert "percent-return" in packet["builder"]["excluded_source_contracts"]["regime_diagnostics"]


def test_file_loader_verifies_bounded_snapshot_and_byte_checksum(tmp_path: Path) -> None:
    frame = _frame()
    input_root = tmp_path / "inputs"
    input_root.mkdir()
    snapshot_path = input_root / "sealed.csv"
    snapshot_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    snapshot_path.write_bytes(snapshot_bytes)
    snapshot_sha = hashlib.sha256(snapshot_bytes).hexdigest()
    source = _saved_backtest(frame)
    source["input_snapshot"] = {"path": str(snapshot_path), "sha256": snapshot_sha}
    artifact = tmp_path / "strategy_backtests.json"
    artifact.write_text(json.dumps(source, indent=2), encoding="utf-8")

    packet = build_reliability_evidence_from_files(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )

    assert packet["builder"]["source_frame_verified"] is True
    assert packet["builder"]["sealed_snapshot_verified"] is True
    assert packet["builder"]["source_artifact_sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert packet["builder"]["sealed_snapshot_sha256_observed"] == snapshot_sha

    outside = tmp_path / "outside.csv"
    outside.write_bytes(snapshot_bytes)
    source["input_snapshot"] = {
        "path": str(outside),
        "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
    }
    artifact.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ValueError, match="outside"):
        build_reliability_evidence_from_files(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=input_root,
        )


def test_verified_path_result_ignores_raw_positive_claims_and_stays_not_ready(
    tmp_path: Path,
) -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    # These fields deliberately resemble a complete positive gate packet.  The
    # path verifier must rebuild its own packet and never evaluate this mapping.
    source["status"] = "EVAL_READY"
    source["methodology"] = {
        "rules_frozen_before_holdout": True,
        "independent_holdout": True,
        "preregistered_at": "2023-01-01",
    }
    source["reliability_evidence"] = {
        "status": "EVAL_READY",
        "methodology": {
            "rules_frozen_before_holdout": True,
            "independent_holdout": True,
            "experiment_id": "forged-positive-claim",
        },
        "regimes": {
            "results": [
                {"regime": name, "sample_size": 999, "net_expectancy_r": 9.0}
                for name in ("bull", "bear", "sideways", "high_volatility")
            ]
        },
        "stability": {"score": 1.0, "positive_windows": 99, "total_windows": 99},
        "shadow_trading": {"prospective": True, "immutable_ledger": True},
        "paper_trading": {
            "prospective": True,
            "immutable_ledger": True,
            "independent_reviewer_approved": True,
        },
    }
    artifact, input_root, _ = _write_saved_backtest(tmp_path, source, frame)

    verified = build_verified_reliability_result(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )

    assert verified["result"]["status"] == STATUS_NOT_READY
    assert verified["receipt"]["status"] == STATUS_NOT_READY
    assert verified["packet"]["builder"]["unverified_extension_present_and_ignored"] is True
    assert verified["packet"]["methodology"]["experiment_id"] is None
    assert verified["result"]["evaluation_account_authorized"] is False
    assert verified["result"]["live_trading_authorized"] is False
    assert verified["receipt"]["evaluation_account_authorized"] is False
    assert verify_reliability_receipt(
        verified,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
    )


def test_verified_path_result_fails_closed_on_snapshot_checksum_or_path_tampering(
    tmp_path: Path,
) -> None:
    frame = _frame()
    source = _saved_backtest(frame)
    artifact, input_root, snapshot = _write_saved_backtest(tmp_path, source, frame)
    verified = build_verified_reliability_result(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )

    snapshot.write_bytes(snapshot.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="checksum mismatch"):
        build_verified_reliability_result(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=input_root,
        )
    assert not verify_reliability_receipt(
        verified,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
    )

    outside = tmp_path / "outside.csv"
    outside_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    outside.write_bytes(outside_bytes)
    source["input_snapshot"] = {
        "path": str(outside),
        "sha256": hashlib.sha256(outside_bytes).hexdigest(),
    }
    artifact.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ValueError, match="outside"):
        build_verified_reliability_result(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=input_root,
        )


def test_verified_receipt_is_deterministic_and_rejects_self_consistent_forgery(
    tmp_path: Path,
) -> None:
    frame = _frame()
    artifact, input_root, _ = _write_saved_backtest(
        tmp_path, _saved_backtest(frame), frame
    )

    first = build_verified_reliability_result(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )
    second = build_verified_reliability_result(
        artifact,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )

    assert first == second
    assert first["receipt"]["artifact_sha256"] == hashlib.sha256(
        artifact.read_bytes()
    ).hexdigest()
    assert first["receipt"]["snapshot_sha256"] == source_snapshot_sha(
        first["packet"]
    )
    assert first["receipt"]["packet_sha256"] == canonical_sha256(first["packet"])
    assert first["receipt"]["result_sha256"] == canonical_sha256(first["result"])
    assert verify_reliability_receipt(
        first,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
    )

    # Even recomputing every public digest cannot turn caller-authored positive
    # claims into a verifier result: verification rebuilds from the files.
    forged = copy.deepcopy(first)
    forged["result"]["status"] = "EVAL_READY"
    forged["result"]["evaluation_account_authorized"] = True
    forged["receipt"]["status"] = "EVAL_READY"
    forged["receipt"]["result_sha256"] = canonical_sha256(forged["result"])
    forged["receipt"]["receipt_sha256"] = canonical_sha256(
        {
            key: value
            for key, value in forged["receipt"].items()
            if key != "receipt_sha256"
        }
    )
    assert not verify_reliability_receipt(
        forged,
        strategy_backtest_path=artifact,
        allowed_snapshot_root=input_root,
    )


def source_snapshot_sha(packet: dict) -> str:
    """Read the builder-observed sealed snapshot digest for receipt assertions."""
    return packet["builder"]["sealed_snapshot_sha256_observed"]

