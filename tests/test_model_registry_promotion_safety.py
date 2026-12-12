"""Regression tests for candidate-only ML retraining and promotion safety."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from src.ml import model_registry


def _seed_registry(path: Path, production: str = "production.pkl") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / production).write_bytes(b"frozen production model")
    path.write_text(
        json.dumps(
            {
                "production": production,
                "candidates": [],
                "metrics": {production: {"sharpe": 0.7}},
                "history": [],
            }
        ),
        encoding="utf-8",
    )


def test_candidate_registration_never_changes_production_pointer(tmp_path: Path) -> None:
    registry_path = tmp_path / "models" / "model_registry.json"
    _seed_registry(registry_path)
    candidate = registry_path.parent / "candidate.pkl"
    candidate.write_bytes(b"new candidate bytes")

    entry = model_registry.register_candidate(
        candidate,
        {"sharpe": 9.9, "accuracy": 0.99},
        registry_path=registry_path,
    )
    saved = model_registry.load_registry(registry_path=registry_path)

    assert entry["promotion_status"] == "candidate_only"
    assert entry["automatic_promotion_allowed"] is False
    assert saved["production"] == "production.pkl"
    assert saved["history"][-1]["production_before"] == "production.pkl"
    assert saved["history"][-1]["production_after"] == "production.pkl"
    assert saved["promotion_policy"]["automatic_promotion_allowed"] is False


def test_legacy_register_model_is_candidate_only_even_with_higher_sharpe(
    tmp_path: Path,
) -> None:
    registry_path = tmp_path / "models" / "model_registry.json"
    _seed_registry(registry_path)
    candidate = registry_path.parent / "candidate.pkl"
    candidate.write_bytes(b"new candidate bytes")

    promoted = model_registry.register_model(
        candidate,
        {"sharpe": 100.0},
        registry_path=registry_path,
    )

    assert promoted is False
    assert model_registry.load_registry(registry_path=registry_path)["production"] == "production.pkl"


def test_manual_promotion_fails_closed_even_with_positive_caller_claims(
    tmp_path: Path,
) -> None:
    registry_path = tmp_path / "models" / "model_registry.json"
    _seed_registry(registry_path)
    candidate = registry_path.parent / "candidate.pkl"
    candidate.write_bytes(b"new candidate bytes")
    model_registry.register_candidate(candidate, {}, registry_path=registry_path)
    strong_audit = {"audit_ok": True, "receipt_verified": True, "status": "EVAL_READY"}
    signed_review = {
        "verified": True,
        "signature_verified": True,
        "approved": True,
        "independent_attestation_present": True,
    }

    gate = model_registry.manual_promotion_gate(
        candidate.name,
        reliability_audit=strong_audit,
        reviewer_verification=signed_review,
        registry_path=registry_path,
    )
    assert gate["promotion_allowed"] is False
    assert gate["checks"]["signed_candidate_digest_binding"] is False
    assert gate["checks"]["manual_promotion_implementation_available"] is False
    with pytest.raises(model_registry.PromotionNotAuthorizedError):
        model_registry.promote_candidate(
            candidate.name,
            reliability_audit=strong_audit,
            reviewer_verification=signed_review,
            registry_path=registry_path,
        )
    assert model_registry.load_registry(registry_path=registry_path)["production"] == "production.pkl"


def test_main_train_registers_candidate_only(tmp_path: Path, monkeypatch) -> None:
    import main

    fake_main = tmp_path / "main.py"
    fake_main.write_text("# test path\n", encoding="utf-8")
    registry_path = tmp_path / "models" / "model_registry.json"
    _seed_registry(registry_path)
    frame = pd.DataFrame(
        {
            "Open": [100.0] * 100,
            "High": [101.0] * 100,
            "Low": [99.0] * 100,
            "Close": [100.0] * 100,
            "Volume": [1_000_000] * 100,
        },
        index=pd.date_range("2025-01-01", periods=100, freq="B"),
    )

    class Fetcher:
        def get_data(self, *_args):
            return frame

    class Predictor:
        def train(self, *_args):
            return True

        def save(self, path):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"trained candidate")

        def evaluate_30day_sharpe(self, _data):
            return {"sharpe": 50.0, "accuracy": 0.99, "trades_simulated": 100}

    monkeypatch.setattr(main, "__file__", str(fake_main))
    monkeypatch.setattr(main, "SOXL_HOLDINGS", ["AMD"])
    monkeypatch.setattr(main, "YahooDataFetcher", Fetcher)
    monkeypatch.setattr(model_registry, "REGISTRY_PATH", registry_path)
    monkeypatch.setattr(sys, "argv", ["main.py", "train", "--candidate-only"])
    monkeypatch.setattr("src.ml.predictor.MLPredictor", Predictor)
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)

    result = main.run_train()
    saved = model_registry.load_registry(registry_path=registry_path)

    assert result["promotion_status"] == "candidate_only"
    assert saved["production"] == "production.pkl"
    assert len(saved["candidates"]) == 1


def test_weekly_scheduler_dispatches_candidate_only_training() -> None:
    from src.app import auto_backtest

    calls: list[list[str]] = []
    with patch.object(
        auto_backtest,
        "_run_command",
        side_effect=lambda command, **_kwargs: calls.append(command) or True,
    ):
        auto_backtest.weekly_retrain()

    assert calls == [
        [
            sys.executable,
            "main.py",
            "train",
            "--model",
            "random_forest",
            "--candidate-only",
        ]
    ]


def test_main_cli_routes_train_to_candidate_only_handler(monkeypatch) -> None:
    import main

    calls: list[str] = []
    monkeypatch.setattr(main, "banner", lambda: None)
    monkeypatch.setattr(main, "run_train", lambda: calls.append("train"))
    monkeypatch.setattr(sys, "argv", ["main.py", "train", "--candidate-only"])

    main.main()

    assert calls == ["train"]


def test_main_auto_once_routes_to_active_candidate_scheduler(monkeypatch) -> None:
    import main
    from src.app import auto_backtest

    calls: list[str] = []
    monkeypatch.setattr(
        auto_backtest,
        "run_all_once",
        lambda: calls.append("once") or {"success": True},
    )
    monkeypatch.setattr(sys, "argv", ["main.py", "auto", "--once"])

    main.run_auto()

    assert calls == ["once"]

