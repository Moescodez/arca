"""registry_closure_v1: append-only closures for open registrations, refusing closed, unknown or kept-open ones."""
import json

import pytest

from src.research import experiment_registry as registry
from src.research import registry_closures as RC


@pytest.fixture
def reg(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "experiment_registry.jsonl")
    for sid in ("A", "B", "C", "D"):
        registry.register_experiment(hypothesis="h", strategy_id=sid, spec_sha256="s" + sid, parameters={}, instrument="X",
                                     timeframe="1m", partition="dev", status="PREREGISTERED", timestamp="2026-11-01", source="t")
    return {r["strategy_id"]: r["experiment_id"] for r in registry.read_registry()}


def items(ids):
    return [
        {"experiment_id": ids["A"], "strategy_id": "A", "proposed_event": {"event_type": "experiment_outcome", "status": "NO_SUPPORTED_EDGE",
                                                                           "status_is_quoted": True, "source": "r.md"}, "evidence": ["r.md"]},
        {"experiment_id": ids["B"], "strategy_id": "B", "proposed_event": {"event_type": "experiment_disposition", "status": "WITHDRAWN_UNRUN",
                                                                           "not_run_reason": "BLOCKED_DATA"}},
        {"experiment_id": ids["C"], "strategy_id": "C", "proposed_event": {"event_type": "experiment_disposition", "status": "SUPERSEDED",
                                                                           "superseded_by_strategy_id": "C_1"}},
    ]


def test_closures_append_once_and_close_the_rows(reg):
    ev = RC.plan(items(reg), registry.read_registry(), keep_open=set(), approval="t", recorded_at="2026-11-20", source="t")
    assert [e["event_type"] for e in ev] == ["experiment_outcome", "experiment_disposition", "experiment_disposition"]
    assert ev[1]["outcome_event_id"] is None and ev[1]["convention"] == RC.CONVENTION
    assert RC.write(ev) == {"events": 3, "written": 3, "already_present": 0}
    assert set(RC.open_registrations(registry.read_registry())) == {reg["D"]}
    with pytest.raises(ValueError, match="not an open registration"):
        RC.plan(items(reg), registry.read_registry(), keep_open=set(), approval="t", recorded_at="2026-11-20", source="t")
    rows = registry.read_registry()
    prev = "0" * 64
    for r in rows:                                   # the chain still verifies
        assert r["previous_checksum"] == prev
        prev = r["event_checksum"]


def test_refusals(reg):
    it = items(reg)
    assert len(RC.plan(it, registry.read_registry(), keep_open={reg["A"]}, approval="t", recorded_at="x", source="t")) == 2
    bad = [dict(it[1], strategy_id="Z")]
    with pytest.raises(ValueError, match="mismatch"):
        RC.plan(bad, registry.read_registry(), keep_open=set(), approval="t", recorded_at="x", source="t")
    odd = [dict(it[1], proposed_event={"event_type": "experiment_disposition", "status": "PROMOTED"})]
    with pytest.raises(ValueError, match="unsupported"):
        RC.plan(odd, registry.read_registry(), keep_open=set(), approval="t", recorded_at="x", source="t")
    with pytest.raises(ValueError, match="twice"):
        RC.plan([it[1], it[1]], registry.read_registry(), keep_open=set(), approval="t", recorded_at="x", source="t")
