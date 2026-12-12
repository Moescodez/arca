import json

import pytest

from src.research import experiment_registry as registry


def test_registry_is_append_only_and_restart_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    kwargs = dict(hypothesis="h", strategy_id="s", spec_sha256="abc", parameters={"x": 1},
                  instrument="NQ", timeframe="5m", partition="development", status="RECONSTRUCTED_VERIFIED",
                  timestamp="2026-01-01T00:00:00Z", outcome={"p_value": .01}, source="test")
    assert registry.register_experiment(**kwargs) is True
    assert registry.register_experiment(**kwargs) is False
    assert len(registry.read_registry()) == 1


def test_registry_detects_tampering(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    registry.append_event({"event_id": "x", "event_type": "test"})
    registry.PATH.write_text(registry.PATH.read_text().replace('"event_type":"test"', '"event_type":"bad"'))
    with pytest.raises(RuntimeError, match="checksum"):
        registry.read_registry()


def test_registry_trial_count_feeds_multiplicity(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    for index, value in enumerate((.01, .04)):
        registry.register_experiment(hypothesis="h", strategy_id=f"s{index}", spec_sha256=str(index),
            parameters={}, instrument="NQ", timeframe="5m", partition="development",
            status="RECONSTRUCTED_VERIFIED", timestamp=str(index), outcome={"p_value": value}, source="test")
    status = registry.registry_multiple_testing()
    assert status["registered_trials"] == 2
    assert status["trials_with_p_values"] == 2
    assert status["qualification_ready"] is True


def test_outcome_links_to_one_preregistration_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    registry.register_experiment(
        hypothesis="h", strategy_id="s", spec_sha256="abc",
        parameters={"plan_sha256": "plan"}, instrument="NQ", timeframe="5m",
        partition="development", status="PREREGISTERED_EXPLORATORY",
        timestamp="2026-01-01T00:00:00Z", source="plan", outcome=None,
    )
    kwargs = dict(strategy_id="s", plan_sha256="plan", outcome={"net": 1.0},
                  status="DEVELOPMENT_EXPLORATORY_COMPLETE", source="result",
                  recorded_at="2026-01-02T00:00:00Z")
    assert registry.record_experiment_outcome(**kwargs) is True
    assert registry.record_experiment_outcome(**kwargs) is False
    rows = registry.read_registry()
    assert len(rows) == 2
    assert rows[1]["experiment_id"] == rows[0]["experiment_id"]


def test_spec_outcome_links_to_one_preregistration_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    registry.register_experiment(
        hypothesis="h", strategy_id="native", spec_sha256="spec",
        parameters={"native": True}, instrument="M2K", timeframe="1m",
        partition="development", status="PREREGISTERED_DEVELOPMENT_SIZING",
        timestamp="2026-01-01T00:00:00Z", source="plan", outcome=None,
    )
    kwargs = dict(strategy_id="native", spec_sha256="spec", outcome={"net": 2.0},
                  status="DEVELOPMENT_SIZING_COMPLETE", source="native.csv",
                  recorded_at="2026-01-02T00:00:00Z")
    assert registry.record_spec_experiment_outcome(**kwargs) is True
    assert registry.record_spec_experiment_outcome(**kwargs) is False
    rows = registry.read_registry()
    assert len(rows) == 2
    assert rows[1]["experiment_id"] == rows[0]["experiment_id"]


def test_outcome_correction_preserves_both_results_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    registry.register_experiment(
        hypothesis="h", strategy_id="native", spec_sha256="spec",
        parameters={"native": True}, instrument="M2K", timeframe="5m",
        partition="development", status="PREREGISTERED_DEVELOPMENT_SIZING",
        timestamp="2026-01-01T00:00:00Z", source="plan", outcome=None,
    )
    common = dict(
        strategy_id="native", spec_sha256="spec",
        status="DEVELOPMENT_SIZING_COMPLETE", source="native.csv",
        recorded_at="2026-01-02T00:00:00Z",
    )
    registry.record_spec_experiment_outcome(outcome={"net": 1.0}, **common)
    registry.record_spec_experiment_outcome(outcome={"net": 2.0}, **common)
    outcomes = [row for row in registry.read_registry()
                if row["event_type"] == "experiment_outcome"]
    kwargs = dict(
        strategy_id="native", spec_sha256="spec",
        superseded_result_sha256=outcomes[0]["result_sha256"],
        replacement_result_sha256=outcomes[1]["result_sha256"],
        reason="wrong native export settings", source="reconciliation",
        recorded_at="2026-01-03T00:00:00Z",
    )
    assert registry.record_spec_outcome_correction(**kwargs) is True
    assert registry.record_spec_outcome_correction(**kwargs) is False
    rows = registry.read_registry()
    assert len(rows) == 4
    assert rows[-1]["status"] == "SUPERSEDED_INVALID_EXPORT"
    assert rows[-1]["replacement_result_sha256"] == outcomes[1]["result_sha256"]
