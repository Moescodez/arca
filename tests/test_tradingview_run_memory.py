"""Run memory: classification, alias proposals (never applied without approval), workflow use of approved aliases."""
import json
import time
from pathlib import Path
import pytest
from src.research import tradingview_run_memory as m
from src.research import tradingview_workflow as wf


def make_job(home, name, outcome, steps, screens=(), version="native-development-v9", prior=None):
    f = home / name; (f / "actions").mkdir(parents=True)
    (f / "outcome.json").write_text(json.dumps(outcome)); (f / "steps.json").write_text(json.dumps(steps))
    (f / "registration.json").write_text(json.dumps({"version": version}))
    if prior:
        (f / "prior-editor.json").write_text(json.dumps({"title": prior, "source": "x"}))
    for i, labels in enumerate(screens):
        nodes = [{"role": r, "title": "", "description": l, "path": [k]} for k, (r, l) in enumerate(labels)]
        (f / "actions" / f"response-{i}.json").write_text(json.dumps({"returncode": 0, "stdout": json.dumps({"nodes": nodes})}))
    return f


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "HOME", tmp_path / "nw"); monkeypatch.setattr(m, "LEDGER", tmp_path / "nw" / "run-memory.json")
    monkeypatch.setattr(m, "ALIASES", tmp_path / "aliases.json")
    (tmp_path / "nw").mkdir()
    return tmp_path / "nw"


def test_known_new_and_legacy_failures_are_told_apart(home):
    make_job(home, "a1", {"state": "blocked", "error": "NativeBlocked: Approved MNQ symbol is not active"}, [])
    make_job(home, "a2", {"state": "blocked", "error": "Something nobody has seen"}, [])
    make_job(home, "a3", {"state": "blocked", "error": "RuntimeError: Geometry missing"}, [], version="native-development-v1")
    make_job(home, "a4", {"state": "completed", "restored": True}, [])
    rows = {r["job"]: r for r in m.build()["jobs"]}
    assert rows["a1"]["signatures"] == ["wrong_symbol_on_new_layout"] and not rows["a1"]["new_failure"]
    assert rows["a2"]["new_failure"] and rows["a3"]["legacy"] and not rows["a3"]["new_failure"] and rows["a4"]["passed"]


def test_a_renamed_control_becomes_a_proposal_not_a_change(home):
    steps = [{"operation": "control", "label": "Save"}, {"operation": "control", "label": "Owner script"},
             {"operation": "restore_editor", "outcome": "verified"}]
    make_job(home, "b1", {"state": "blocked", "error": "NativeBlocked: Observable postcondition timed out"}, steps,
             screens=[[("AXButton", "Collapse strategy report"), ("AXButton", "Settings")]], prior="Owner script")
    ledger = m.build()
    assert [(p["wanted"], p["candidate"]) for p in ledger["alias_proposals"]] == [("Close strategy report", "Collapse strategy report")]
    assert m.approved_aliases() == {}                                      # nothing applied without approval
    m.approve("Close strategy report", "Collapse strategy report")
    assert m.approved_aliases() == {"Close strategy report": ["Collapse strategy report"]}
    assert m.build()["alias_proposals"] == []                              # approved proposals are not repeated


def test_workflow_uses_only_approved_aliases_and_records_it(home, monkeypatch):
    s = object.__new__(wf.Session)
    s.steps, s.deadline = [], time.monotonic() + 30
    s.record = lambda name, outcome, **d: s.steps.append((name, outcome, d))
    state = {"nodes": [{"role": "AXButton", "title": "", "description": "Collapse strategy report", "value": "", "path": [1]}]}
    assert s.nodes("Close strategy report", "AXButton", state) == []
    m.approve("Close strategy report", "Collapse strategy report")
    del s._aliases
    assert len(s.nodes("Close strategy report", "AXButton", state)) == 1
    assert s.nodes("Close strategy report", "AXStaticText", state) == []     # role must still match
    assert s.steps == [("alias_used", "approved", {"label": "Close strategy report", "alias": "Collapse strategy report"})]
