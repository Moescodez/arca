"""Tests for sealed, exact-strategy regime and stability diagnostics."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research.regime_stability_evidence import (
    REQUIRED_REGIMES,
    build_exact_strategy_regime_stability,
    point_in_time_regime_features,
)
from src.research.reliability_evidence import build_reliability_evidence_from_files
from src.research.reliability_gate import STATUS_NOT_READY, evaluate_reliability


ROOT = Path(__file__).resolve().parents[1]
QQQ_ARTIFACT = ROOT / "data/research/companies/QQQ/strategy_backtests.json"
QQQ_INPUTS = ROOT / "reports/backtests/QQQ/inputs"

if not QQQ_ARTIFACT.exists():
    # data/ is gitignored, so clean checkouts (CI) do not have the QQQ evidence artifact.
    pytest.skip("QQQ strategy_backtests.json not present (data/ is gitignored)", allow_module_level=True)


def _current_artifact_as_of() -> str:
    payload = json.loads(QQQ_ARTIFACT.read_text(encoding="utf-8"))
    provenance = (payload.get("data_provenance") or {}).get("QQQ:1d") or {}
    candidates = [
        value
        for value in (
            provenance.get("bar_completeness_checked_at"),
            payload.get("fetched_at"),
            payload.get("updated_at"),
        )
        if value
    ]
    assert candidates
    return max(
        pd.Timestamp(str(value)).date().isoformat() for value in candidates
    )


AS_OF = _current_artifact_as_of()


@pytest.fixture(scope="module")
def current_code_qqq_fixture(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, Path]:
    """Create valid disposable evidence bound to copied current source bytes."""
    fixture_root = tmp_path_factory.mktemp("regime-stability-root")
    artifact = json.loads(QQQ_ARTIFACT.read_text(encoding="utf-8"))
    implementation_paths = sorted(artifact["validation"]["implementation_hashes"])
    fixture_source_paths = implementation_paths + [
        "src/research/regime_stability_evidence.py"
    ]
    for relative in fixture_source_paths:
        destination = fixture_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    artifact["validation"]["implementation_hashes"] = {
        relative: hashlib.sha256((fixture_root / relative).read_bytes()).hexdigest()
        for relative in implementation_paths
    }
    snapshot_sha = artifact["input_snapshot"]["sha256"]
    input_root = fixture_root / "reports/backtests/QQQ/inputs"
    input_root.mkdir(parents=True)
    snapshot = input_root / f"{snapshot_sha}.csv"
    shutil.copy2(Path(artifact["input_snapshot"]["path"]), snapshot)
    artifact["input_snapshot"]["path"] = str(snapshot)
    artifact_path = fixture_root / "data/research/companies/QQQ/strategy_backtests.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_text(
        json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return artifact_path, input_root, fixture_root


def _synthetic_frame(rows: int = 320) -> pd.DataFrame:
    index = pd.date_range("2024-01-02", periods=rows, freq="B", tz="UTC")
    x = np.arange(rows, dtype=float)
    close = 100 + x * 0.08 + np.sin(x / 9) * 3
    return pd.DataFrame(
        {
            "Open": close - 0.15,
            "High": close + 1.0,
            "Low": close - 1.0,
            "Close": close,
            "Volume": 1_000_000 + x * 100,
        },
        index=index,
    )


def test_point_in_time_features_are_prefix_invariant() -> None:
    frame = _synthetic_frame()
    full = point_in_time_regime_features(frame)
    prefix = point_in_time_regime_features(frame.iloc[:251])

    pd.testing.assert_series_equal(full.iloc[250], prefix.iloc[250])

    mutated_future = frame.copy()
    mutated_future.iloc[251:, mutated_future.columns.get_loc("Close")] *= 10
    mutated_future.iloc[251:, mutated_future.columns.get_loc("High")] *= 10
    changed = point_in_time_regime_features(mutated_future)
    pd.testing.assert_series_equal(full.iloc[250], changed.iloc[250])


def test_qqq_builder_is_bound_deterministic_and_never_promotion_evidence(
    current_code_qqq_fixture: tuple[Path, Path, Path],
) -> None:
    artifact_path, input_root, source_root = current_code_qqq_fixture
    first = build_exact_strategy_regime_stability(
        artifact_path,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
        strategy_source_root=source_root,
    )
    second = build_exact_strategy_regime_stability(
        artifact_path,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
        strategy_source_root=source_root,
    )

    assert first == second
    assert first["gate_eligible"] is False
    assert first["promotion_authorized"] is False
    assert first["evaluation_account_authorized"] is False
    assert first["live_trading_authorized"] is False
    assert first["integrity"]["exact_saved_strategy_replayed"] is True
    assert first["integrity"]["point_in_time_features_only"] is True
    source = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert first["coverage"]["replayed_valid_trade_count"] == source["sample_size"]
    assert first["evidence_sha256"]

    regimes = {row["regime"]: row for row in first["regimes"]["results"]}
    assert set(regimes) == set(REQUIRED_REGIMES)
    assert regimes["bull"]["sample_size"] > 0
    assert regimes["bull"]["net_expectancy_r"] > 0
    assert regimes["bear"]["sample_size"] > 0
    assert regimes["bear"]["net_expectancy_r"] < 0
    assert regimes["high_volatility"]["net_expectancy_r"] < 0
    assert sum(regimes[name]["sample_size"] for name in ("bull", "bear", "sideways")) == source["sample_size"]

    stability = first["stability"]
    assert stability["total_windows"] > 0
    assert 0 <= stability["positive_windows"] <= stability["total_windows"]
    assert stability["score"] == pytest.approx(
        stability["positive_windows"] / stability["total_windows"], abs=0.0001
    )
    assert stability["max_degradation_pct"] is None
    assert stability["window_policy_preregistered"] is False
    assert stability["gate_eligible"] is False


def test_descriptive_qqq_metrics_cannot_turn_current_packet_ready(
    current_code_qqq_fixture: tuple[Path, Path, Path],
) -> None:
    artifact_path, input_root, source_root = current_code_qqq_fixture
    diagnostic = build_exact_strategy_regime_stability(
        artifact_path,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
        strategy_source_root=source_root,
    )
    packet = build_reliability_evidence_from_files(
        artifact_path,
        as_of=AS_OF,
        allowed_snapshot_root=input_root,
    )
    # Exercise the gate's numerical interpretation without changing the
    # production packet.  The diagnostic remains explicitly ineligible.
    preview = copy.deepcopy(packet)
    preview["regimes"] = diagnostic["regimes"]
    preview["stability"] = diagnostic["stability"]
    result = evaluate_reliability(preview, as_of=AS_OF)

    assert diagnostic["gate_eligible"] is False
    assert result["status"] == STATUS_NOT_READY
    assert result["gates"]["regime_bull"]["passed"] is True
    assert result["gates"]["regime_bear"]["passed"] is False
    assert result["gates"]["regime_sideways"]["passed"] is False
    assert result["gates"]["regime_high_volatility"]["passed"] is False
    assert result["gates"]["stability_score"]["passed"] is False
    assert result["gates"]["stability_window_count"]["passed"] is True
    assert result["gates"]["positive_window_ratio"]["passed"] is False
    assert result["gates"]["out_of_sample_stability"]["passed"] is False


def test_builder_rejects_out_of_root_snapshot_and_source_hash_drift(
    tmp_path: Path,
) -> None:
    source = json.loads(QQQ_ARTIFACT.read_text(encoding="utf-8"))
    original_snapshot = Path(source["input_snapshot"]["path"])
    outside_snapshot = tmp_path / "outside.csv"
    outside_snapshot.write_bytes(original_snapshot.read_bytes())
    source["input_snapshot"] = {
        "path": str(outside_snapshot),
        "sha256": hashlib.sha256(outside_snapshot.read_bytes()).hexdigest(),
    }
    artifact = tmp_path / "strategy_backtests.json"
    artifact.write_text(json.dumps(source), encoding="utf-8")

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    with pytest.raises(ValueError, match="outside the allowed"):
        build_exact_strategy_regime_stability(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=allowed,
            strategy_source_root=ROOT,
        )

    allowed_snapshot = allowed / "sealed.csv"
    allowed_snapshot.write_bytes(original_snapshot.read_bytes())
    source["input_snapshot"] = {
        "path": str(allowed_snapshot),
        "sha256": hashlib.sha256(allowed_snapshot.read_bytes()).hexdigest(),
    }
    source["validation"]["implementation_hashes"][
        "src/backtest/pattern_backtester.py"
    ] = "0" * 64
    artifact.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ValueError, match="implementation drift"):
        build_exact_strategy_regime_stability(
            artifact,
            as_of=AS_OF,
            allowed_snapshot_root=allowed,
            strategy_source_root=ROOT,
        )
