"""Tests for the operator-facing, path-only reliability audit."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from src.backtest.execution import METHOD_VERSION, data_fingerprint
from src.research import reliability_audit
from src.research.reliability_audit import (
    audit_registered_reliability,
    audit_saved_reliability,
)
from src.research.reliability_gate import STATUS_NOT_READY


AS_OF = "2025-07-01"


def _write_fixture(root: Path) -> tuple[Path, Path]:
    ticker = "TEST"
    frame = pd.DataFrame(
        {
            "Open": [100.0 + i / 10 for i in range(120)],
            "High": [101.0 + i / 10 for i in range(120)],
            "Low": [99.0 + i / 10 for i in range(120)],
            "Close": [100.25 + i / 10 for i in range(120)],
            "Volume": [1_000_000 + i for i in range(120)],
        },
        index=pd.date_range("2024-01-02", periods=120, freq="B", tz="UTC"),
    )
    snapshot_root = root / "reports" / "backtests" / ticker / "inputs"
    snapshot_root.mkdir(parents=True)
    snapshot = snapshot_root / "sealed.csv"
    snapshot_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    snapshot.write_bytes(snapshot_bytes)

    def window(start: int, end: int, sample_size: int, expectancy: float) -> dict:
        return {
            "start": frame.index[start].isoformat(),
            "end": frame.index[end].isoformat(),
            "sample_size": sample_size,
            "expectancy_r": expectancy,
            "expectancy_ci95": [expectancy - 0.04, expectancy + 0.04],
            "closed_trade_drawdown_pct": -8.0,
        }

    payload = {
        "ticker": ticker,
        "methodology_version": METHOD_VERSION,
        "asset_scope": "underlying_stock_etf_only",
        "max_drawdown": -12.5,
        "input_snapshot": {
            "path": str(snapshot),
            "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
        },
        "validation": {
            "methodology_version": METHOD_VERSION,
            "checks": {"next_open_entry": True, "nonoverlapping_positions": True},
            "windows": {
                "development": window(0, 29, 90, 0.20),
                "validation": window(35, 64, 60, 0.16),
                "holdout": window(70, 119, 45, 0.12),
            },
            "purge_bars": 5,
            "cost_sensitivity": [
                {"cost_bps_per_side": 0.0, "expectancy_r": 0.18},
                {"cost_bps_per_side": 30.0, "expectancy_r": 0.08},
            ],
            "data_hash": data_fingerprint(frame),
            "configuration": {
                "tickers": [ticker],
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
    artifact = root / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(json.dumps(payload), encoding="utf-8")
    return artifact, snapshot


def test_audit_verifies_files_but_does_not_upgrade_missing_evidence(tmp_path: Path) -> None:
    _write_fixture(tmp_path)

    report = audit_saved_reliability("test", project_root=tmp_path, as_of=AS_OF)

    assert report["audit_ok"] is True
    assert report["receipt_verified"] is True
    assert report["status"] == STATUS_NOT_READY
    assert report["passed_gate_count"] < report["total_gate_count"]
    assert report["failed_gate_count"] == len(report["failed_gates"])
    assert {row["key"] for row in report["failed_gates"]} >= {
        "methodology_integrity",
        "regime_bull",
        "stability_score",
        "shadow_integrity",
        "paper_integrity",
    }
    assert report["evaluation_account_authorized"] is False
    assert report["live_trading_authorized"] is False
    assert "verified_evidence" not in report


def test_full_audit_includes_the_content_bound_bundle(tmp_path: Path) -> None:
    _write_fixture(tmp_path)

    report = audit_saved_reliability(
        "TEST",
        project_root=tmp_path,
        as_of=AS_OF,
        include_full_evidence=True,
    )

    assert report["verified_evidence"]["receipt"]["receipt_sha256"] == (
        report["receipt"]["receipt_sha256"]
    )


def test_audit_surfaces_descriptive_regime_receipt_without_changing_gates(
    tmp_path: Path, monkeypatch
) -> None:
    _write_fixture(tmp_path)
    monkeypatch.setattr(
        reliability_audit,
        "build_exact_strategy_regime_stability",
        lambda *args, **kwargs: {
            "classification": "retrospective_descriptive_only",
            "gate_eligible": False,
            "gate_ineligible_reason": "not preregistered",
            "evidence_sha256": "a" * 64,
            "bindings": {
                "strategy_version": "strategy-v1",
                "strategy_manifest_sha256": "b" * 64,
                "snapshot_sha256": "c" * 64,
            },
            "policy": {"policy_sha256": "d" * 64},
            "integrity": {
                "exact_saved_strategy_replayed": True,
                "point_in_time_features_only": True,
                "implementation_hashes_verified": True,
                "costed_r_from_saved_execution": True,
            },
            "regimes": {
                "results": [
                    {"regime": "bull", "sample_size": 20, "net_expectancy_r": 0.1}
                ]
            },
            "stability": {
                "score": 0.5,
                "positive_windows": 3,
                "total_windows": 6,
                "positive_window_ratio": 0.5,
                "max_degradation_pct": None,
                "candidate_window_count": 6,
                "cross_boundary_trade_exclusions": 1,
                "window_policy_preregistered": False,
                "gate_eligible": False,
            },
        },
    )

    report = audit_saved_reliability("TEST", project_root=tmp_path, as_of=AS_OF)

    assert report["status"] == STATUS_NOT_READY
    assert report["passed_gate_count"] < report["total_gate_count"]
    diagnostic = report["regime_stability_diagnostic"]
    assert diagnostic["status"] == "verified_descriptive_only"
    assert diagnostic["gate_eligible"] is False
    assert diagnostic["reliability_gate_effect"] == "none"
    assert diagnostic["stability"]["score"] == 0.5


def test_unavailable_regime_diagnostic_does_not_invalidate_base_receipt(
    tmp_path: Path, monkeypatch
) -> None:
    _write_fixture(tmp_path)

    def unavailable(*args, **kwargs):
        raise ValueError("canonical strategy identity is incomplete")

    monkeypatch.setattr(
        reliability_audit, "build_exact_strategy_regime_stability", unavailable
    )
    report = audit_saved_reliability("TEST", project_root=tmp_path, as_of=AS_OF)

    assert report["audit_ok"] is True
    assert report["receipt_verified"] is True
    assert report["status"] == STATUS_NOT_READY
    assert report["regime_stability_diagnostic"]["status"] == "unavailable"
    assert report["regime_stability_diagnostic"]["reliability_gate_effect"] == "none"


def test_missing_or_tampered_input_fails_closed(tmp_path: Path) -> None:
    missing = audit_saved_reliability("MISSING", project_root=tmp_path, as_of=AS_OF)
    assert missing["status"] == STATUS_NOT_READY
    assert missing["audit_ok"] is False
    assert missing["receipt_verified"] is False
    assert missing["evaluation_account_authorized"] is False

    _, snapshot = _write_fixture(tmp_path)
    snapshot.write_bytes(snapshot.read_bytes() + b"\n")
    tampered = audit_saved_reliability("TEST", project_root=tmp_path, as_of=AS_OF)
    assert tampered["status"] == STATUS_NOT_READY
    assert tampered["audit_ok"] is False
    assert tampered["receipt_verified"] is False
    assert "checksum" in tampered["error"]["message"]


def test_unsafe_ticker_cannot_escape_project_paths(tmp_path: Path) -> None:
    report = audit_saved_reliability("../../QQQ", project_root=tmp_path, as_of=AS_OF)

    assert report["status"] == STATUS_NOT_READY
    assert report["audit_ok"] is False
    assert report["error"]["type"] == "ValueError"


def test_registered_audit_deduplicates_active_v2_candidates_and_stays_read_only(
    tmp_path: Path, monkeypatch
) -> None:
    _write_fixture(tmp_path)
    prospective = tmp_path / "data" / "research" / "prospective"
    monkeypatch.setattr(
        "src.research.prospective_validation.audit_prospective_ledgers",
        lambda **_: {
            "candidates": [
                {"ticker": "TEST", "lifecycle_status": "active_v2"},
                {"ticker": "TEST", "lifecycle_status": "active_v2"},
                {"ticker": "OLD", "lifecycle_status": "superseded"},
            ]
        },
    )

    report = audit_registered_reliability(
        project_root=tmp_path,
        prospective_root=prospective,
        as_of=AS_OF,
    )

    assert report["status"] == STATUS_NOT_READY
    assert report["candidate_count"] == 1
    assert report["verified_receipt_count"] == 1
    assert report["eval_ready_research_evidence_count"] == 0
    assert report["tickers"] == ["TEST"]
    assert report["evaluation_account_authorized"] is False
    assert report["live_trading_authorized"] is False


def test_registered_audit_reports_not_started_without_active_v2(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "src.research.prospective_validation.audit_prospective_ledgers",
        lambda **_: {"candidates": []},
    )

    report = reliability_audit.audit_registered_reliability(
        project_root=tmp_path,
        as_of=AS_OF,
    )

    assert report["status"] == "not_started"
    assert report["candidate_count"] == 0
    assert report["reports"] == []
