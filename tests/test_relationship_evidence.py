"""Focused tests for source-bounded observational relationship evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research import relationship_evidence as relationship_module
from src.research.relationship_evidence import (
    _primary_association,
    _stability,
    build_relationship_evidence,
)


def _write_price_snapshot(
    root: Path,
    symbol: str,
    returns: np.ndarray,
    *,
    dates: pd.DatetimeIndex,
    observed_at: str | None = None,
) -> dict[str, str]:
    close = 100.0 * np.cumprod(1.0 + returns)
    frame = pd.DataFrame(
        {
            "Open": close,
            "High": close * 1.002,
            "Low": close * 0.998,
            "Close": close,
            "Volume": np.full(len(close), 1_000_000),
        },
        index=dates,
    )
    path = root / f"{symbol}.csv"
    payload = frame.to_csv().encode("utf-8")
    path.write_bytes(payload)
    if observed_at is None:
        observed_at = (dates[-1] + pd.Timedelta(hours=22)).isoformat() + "Z"
    snapshot_sha256 = hashlib.sha256(payload).hexdigest()
    manifest = {
        "input_snapshot": {"path": str(path), "sha256": snapshot_sha256},
        "data_provenance": {
            f"{symbol}:1d": {
                "bars": len(frame),
                "last_bar": str(dates[-1]),
                "source": "synthetic_test_fixture",
                "bar_completeness_checked_at": observed_at,
            }
        },
        "fetched_at": observed_at,
        "updated_at": observed_at,
    }
    manifest_path = root / f"{symbol}_manifest.json"
    manifest_payload = json.dumps(manifest, sort_keys=True).encode("utf-8")
    manifest_path.write_bytes(manifest_payload)
    return {
        "path": str(path),
        "sha256": snapshot_sha256,
        "observed_at": observed_at,
        "manifest_path": str(manifest_path),
        "manifest_sha256": hashlib.sha256(manifest_payload).hexdigest(),
    }


def _write_structural_snapshot(root: Path) -> dict[str, str]:
    source = {
        "schema_version": "structural_exposure_snapshot_v1",
        "observed_at": "2025-08-01T20:00:00Z",
        "relationships": [
            {
                "source_symbol": "NVDA",
                "target_symbol": "QQQ",
                "relationship_type": "constituent_of",
                "value": 8.1,
                "unit": "weight_percent",
                "effective_at": "2025-07-31T20:00:00Z",
                "source": {
                    "publisher": "example index provider",
                    "document_id": "saved-constituents-2025-07-31",
                    "published_at": "2025-07-31T21:00:00Z",
                },
            },
            {
                "source_symbol": "ABC",
                "target_symbol": "XYZ",
                "relationship_type": "competitor_peer",
                "value": None,
                "effective_at": "2025-07-31T20:00:00Z",
                "source": {
                    "publisher": "example taxonomy provider",
                    "document_id": "unrelated-record",
                    "published_at": "2025-07-31T21:00:00Z",
                },
            },
        ],
    }
    payload = json.dumps(source, sort_keys=True).encode("utf-8")
    path = root / "structural.json"
    path.write_bytes(payload)
    return {"path": str(path), "sha256": hashlib.sha256(payload).hexdigest()}


def _synthetic_inputs(root: Path) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    rng = np.random.default_rng(20261020)
    rows = 420
    dates = pd.bdate_range("2024-01-02", periods=rows)
    market = rng.normal(0.0002, 0.007, rows)
    leader = 0.65 * market + rng.normal(0.0001, 0.006, rows)
    target = 0.45 * market + rng.normal(0.0001, 0.003, rows)
    target[1:] += 0.80 * leader[:-1]
    snapshots = {
        "QQQ": _write_price_snapshot(root, "QQQ", target, dates=dates),
        "NVDA": _write_price_snapshot(root, "NVDA", leader, dates=dates),
        "SPY": _write_price_snapshot(root, "SPY", market, dates=dates),
    }
    return snapshots, _write_structural_snapshot(root)


def test_builds_separated_source_bound_evidence_without_causal_claim(tmp_path: Path) -> None:
    snapshots, structural = _synthetic_inputs(tmp_path)
    kwargs = {
        "target_symbol": "QQQ",
        "candidate_symbols": ["NVDA"],
        "price_snapshots": snapshots,
        "allowed_input_root": tmp_path,
        "as_of": "2026-10-20T21:00:00Z",
        "benchmark_symbol": "SPY",
        "regime_symbol": "SPY",
        "structural_snapshot": structural,
        "horizons": (1, 5),
        "lags": (1, 2),
        "regimes": ("all", "bull", "bear", "high_volatility"),
        "min_samples": 20,
    }

    packet = build_relationship_evidence(**kwargs)
    repeated = build_relationship_evidence(**kwargs)

    assert packet["packet_sha256"] == repeated["packet_sha256"]
    assert packet["causality_assessment"]["status"] == "not_established"
    assert packet["causality_assessment"]["one_stock_causes_another"] is False
    assert len(packet["input_bindings"]) == 3
    assert all(len(item["sha256"]) == 64 for item in packet["input_bindings"])

    structural_rows = packet["structural_exposures"]["relationships"]
    assert len(structural_rows) == 1  # unrelated records are not copied into the packet
    assert structural_rows[0]["relationship_type"] == "constituent_of"
    assert structural_rows[0]["price_impact_direction"] == "not_inferred"
    assert structural_rows[0]["causal_status"] == "not_established"

    same_window = packet["contemporaneous_associations"]
    assert same_window
    assert all(row["interpretation_class"] == "contemporaneous_association_only" for row in same_window)
    assert all(row["causal_status"] == "not_established" for row in same_window)
    assert all(row["multiple_testing_method"] == "holm_bonferroni" for row in same_window)
    eligible = [row for row in same_window if row["inference_eligible"]]
    assert eligible
    assert all(
        (row["benchmark_adjusted_association"] or row["raw_association"])[
            "inference_method"
        ]
        == "moving_block_bootstrap_ci_and_block_permutation_null"
        for row in eligible
    )
    discontinuous = [
        row
        for row in same_window
        if row["sample_eligible"] and row["regime_episode_count"] > 1
    ]
    assert discontinuous
    assert all(row["screen_status"] == "inference_withheld" for row in discontinuous)
    assert all(
        "discontinuous_regime_requires_episode_aware_inference"
        in row["inference_withheld_reasons"]
        for row in discontinuous
    )
    assert packet["implementation_binding"]["module_sha256"]
    assert packet["implementation_binding"]["market_session_module_sha256"]
    assert packet["implementation_binding"]["timezone"]["key"] == "America/New_York"

    hypotheses = packet["lead_lag_hypotheses"]
    assert hypotheses
    lead_one = next(
        row
        for row in hypotheses
        if row["horizon_common_observations"] == 1
        and row["lag_windows"] == 1
        and row["regime_at_candidate_close"] == "all"
    )
    assert lead_one["primary_metric"] == "benchmark_residual_pearson"
    assert lead_one["primary_r"] > 0.6
    assert lead_one["adjusted_p_value"] <= 0.05
    assert lead_one["temporal_sign_stability"]["same_nonzero_sign"] is True
    assert lead_one["screen_status"] == "exploratory_association_not_predictive_or_causal"
    assert lead_one["predictive_validation_status"] == "not_established"
    assert lead_one["causal_status"] == "not_established"


def test_fail_closed_on_checksum_escape_and_incomplete_daily_bar(tmp_path: Path) -> None:
    dates = pd.DatetimeIndex(["2026-10-19", "2026-10-20"])
    returns = np.array([0.0, 0.01])
    target = _write_price_snapshot(
        tmp_path,
        "QQQ",
        returns,
        dates=dates,
        observed_at="2026-10-20T16:00:00Z",
    )
    candidate = _write_price_snapshot(
        tmp_path,
        "NVDA",
        returns,
        dates=dates,
        observed_at="2026-10-20T16:00:00Z",
    )
    base = {
        "target_symbol": "QQQ",
        "candidate_symbols": ["NVDA"],
        "price_snapshots": {"QQQ": target, "NVDA": candidate},
        "allowed_input_root": tmp_path,
        "as_of": "2026-10-20T16:00:00Z",  # noon ET: Oct 20 daily bar is incomplete
        "horizons": (1,),
        "lags": (1,),
        "regimes": ("all",),
        "min_samples": 10,
    }

    with pytest.raises(ValueError, match="incomplete daily bar when it was observed"):
        build_relationship_evidence(**base)

    tampered = {key: dict(value) for key, value in base["price_snapshots"].items()}
    tampered["NVDA"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="checksum mismatch"):
        build_relationship_evidence(
            **{
                **base,
                "price_snapshots": tampered,
                "as_of": "2026-10-20T21:00:00Z",
            }
        )

    outside = tmp_path.parent / "outside.csv"
    outside.write_text("Date,Close\n2026-10-19,100\n", encoding="utf-8")
    outside_payload = outside.read_bytes()
    escaped = {key: dict(value) for key, value in base["price_snapshots"].items()}
    escaped["NVDA"] = {
        "path": str(outside),
        "sha256": hashlib.sha256(outside_payload).hexdigest(),
    }
    with pytest.raises(ValueError, match="outside the allowed input root"):
        build_relationship_evidence(
            **{
                **base,
                "price_snapshots": escaped,
                "as_of": "2026-10-20T21:00:00Z",
            }
        )


def test_small_regime_slice_remains_explicitly_ineligible(tmp_path: Path) -> None:
    rng = np.random.default_rng(7)
    rows = 80
    dates = pd.bdate_range("2025-01-02", periods=rows)
    target_returns = rng.normal(0.0, 0.01, rows)
    candidate_returns = rng.normal(0.0, 0.01, rows)
    snapshots = {
        "QQQ": _write_price_snapshot(tmp_path, "QQQ", target_returns, dates=dates),
        "NVDA": _write_price_snapshot(tmp_path, "NVDA", candidate_returns, dates=dates),
    }

    packet = build_relationship_evidence(
        target_symbol="QQQ",
        candidate_symbols=["NVDA"],
        price_snapshots=snapshots,
        allowed_input_root=tmp_path,
        as_of="2026-10-20T21:00:00Z",
        horizons=(20,),
        lags=(1,),
        regimes=("all", "high_volatility"),
        min_samples=30,
    )

    assert packet["structural_exposures"]["status"] == "not_provided"
    assert all(not row["sample_eligible"] for row in packet["contemporaneous_associations"])
    assert all(not row["inference_eligible"] for row in packet["contemporaneous_associations"])
    assert all(row["primary_p_value"] is None for row in packet["contemporaneous_associations"])
    assert all(row["screen_status"] == "insufficient_sample" for row in packet["lead_lag_hypotheses"])
    assert packet["methodology"]["multiple_testing"]["method"] == "holm_bonferroni"


def test_rejects_forward_dated_structural_source(tmp_path: Path) -> None:
    snapshots, structural = _synthetic_inputs(tmp_path)
    source = json.loads(Path(structural["path"]).read_text(encoding="utf-8"))
    source["relationships"][0]["source"]["published_at"] = "2027-01-01T00:00:00Z"
    payload = json.dumps(source, sort_keys=True).encode("utf-8")
    Path(structural["path"]).write_bytes(payload)
    structural["sha256"] = hashlib.sha256(payload).hexdigest()

    with pytest.raises(ValueError, match="source was published after as_of"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            structural_snapshot=structural,
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )


def test_rejects_symbol_spoofing_and_duplicate_snapshot_binding(
    tmp_path: Path,
) -> None:
    snapshots, _ = _synthetic_inputs(tmp_path)
    spoofed = {key: dict(value) for key, value in snapshots.items()}
    spoofed["NVDA"] = dict(spoofed["QQQ"])

    with pytest.raises(ValueError, match="requested instrument|share one price"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=spoofed,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )


def test_structural_source_must_exist_when_snapshot_was_observed(
    tmp_path: Path,
) -> None:
    snapshots, structural = _synthetic_inputs(tmp_path)
    source = json.loads(Path(structural["path"]).read_text(encoding="utf-8"))
    source["relationships"][0]["source"]["published_at"] = (
        "2025-08-02T00:00:00Z"
    )
    payload = json.dumps(source, sort_keys=True).encode("utf-8")
    Path(structural["path"]).write_bytes(payload)
    structural["sha256"] = hashlib.sha256(payload).hexdigest()

    with pytest.raises(ValueError, match="published after the snapshot observation"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            structural_snapshot=structural,
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )


def test_rejects_fractional_horizon_and_caps_candidates(tmp_path: Path) -> None:
    snapshots, _ = _synthetic_inputs(tmp_path)
    with pytest.raises(ValueError, match="integers without coercion"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            horizons=(1.5,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )

    with pytest.raises(ValueError, match="at most"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=[f"C{index}" for index in range(13)],
            price_snapshots={},
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )


def test_rejects_future_manifest_custody_timestamp(tmp_path: Path) -> None:
    snapshots, _ = _synthetic_inputs(tmp_path)
    descriptor = snapshots["NVDA"]
    manifest_path = Path(descriptor["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["fetched_at"] = "2027-01-01T00:00:00Z"
    manifest["updated_at"] = "2027-01-01T00:00:00Z"
    payload = json.dumps(manifest, sort_keys=True).encode("utf-8")
    manifest_path.write_bytes(payload)
    descriptor["manifest_sha256"] = hashlib.sha256(payload).hexdigest()

    with pytest.raises(ValueError, match="recorded after as_of"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )


def test_withholds_under_resolved_family_and_caps_plan_before_inputs(
    tmp_path: Path,
) -> None:
    snapshots, _ = _synthetic_inputs(tmp_path)
    packet = build_relationship_evidence(
        target_symbol="QQQ",
        candidate_symbols=["NVDA"],
        price_snapshots=snapshots,
        allowed_input_root=tmp_path,
        as_of="2026-10-20T21:00:00Z",
        benchmark_symbol="SPY",
        horizons=(1,),
        lags=tuple(range(1, 21)),
        regimes=("all", "bull", "bear"),
        min_samples=20,
    )
    policy = packet["methodology"]["multiple_testing"]["lead_lag_inference_policy"]
    assert policy["planned_family_size"] == 60
    assert policy["inference_supported"] is False
    assert "family_exceeds_bounded_inference_limit" in policy["withheld_reasons"]
    assert all(row["primary_p_value"] is None for row in packet["lead_lag_hypotheses"])
    assert all(
        row["screen_status"] in {"inference_withheld", "insufficient_sample"}
        for row in packet["lead_lag_hypotheses"]
    )

    with pytest.raises(ValueError, match="hypothesis plan exceeds"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=[f"C{index}" for index in range(12)],
            price_snapshots={},
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            horizons=tuple(range(1, 253)),
            lags=tuple(range(1, 21)),
            regimes=("all", "bull", "bear", "sideways", "high_volatility"),
            min_samples=20,
        )


def test_stability_never_compares_adjusted_metric_with_raw_fallback() -> None:
    rng = np.random.default_rng(9)
    benchmark = rng.normal(0.0, 0.01, 100)
    shared_noise = rng.normal(0.0, 0.002, 50)
    candidate = benchmark.copy()
    target = benchmark.copy()
    candidate[:50] += shared_noise
    target[:50] += shared_noise
    _, adjusted, metric = _primary_association(
        candidate,
        target,
        candidate_control=benchmark,
        target_control=benchmark,
        infer=False,
    )
    assert adjusted is not None
    assert metric == "benchmark_residual_pearson"

    stability = _stability(
        candidate,
        target,
        candidate_control=benchmark,
        target_control=benchmark,
        required_metric=metric,
    )
    assert stability["first_half_metric"] == metric
    assert stability["second_half_metric"] == metric
    assert stability["first_half_metric_available"] is True
    assert stability["second_half_metric_available"] is False
    assert stability["metric_consistent"] is False
    assert stability["second_half_r"] is None
    assert stability["same_nonzero_sign"] is False


def test_caps_file_budget_and_preflights_structural_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshots, structural = _synthetic_inputs(tmp_path)
    with pytest.raises(ValueError, match="maximum_input_bytes"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            maximum_input_bytes=relationship_module.MAX_INPUT_BYTES + 1,
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )

    price_bytes = sum(
        Path(descriptor["path"]).stat().st_size
        + Path(descriptor["manifest_path"]).stat().st_size
        for descriptor in snapshots.values()
    )
    monkeypatch.setattr(relationship_module, "MAX_TOTAL_INPUT_BYTES", price_bytes)
    with pytest.raises(ValueError, match="aggregate size budget"):
        build_relationship_evidence(
            target_symbol="QQQ",
            candidate_symbols=["NVDA"],
            price_snapshots=snapshots,
            allowed_input_root=tmp_path,
            as_of="2026-10-20T21:00:00Z",
            benchmark_symbol="SPY",
            structural_snapshot=structural,
            horizons=(1,),
            lags=(1,),
            regimes=("all",),
            min_samples=20,
        )
