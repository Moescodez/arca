"""PRE-EARN-DRIFT v1: the acquisition gate, EDGAR stripping, session checks and idempotent registration; the runner's
single-process lock and where its failure record goes. The runner tests point run_v1/ (and so its lock) into a
temporary folder and send every registry call to an in-memory list; no data file is read."""
from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/research/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def acq(tmp_path, monkeypatch):
    m = _load("pre_earn_drift_acquire")
    spec = tmp_path / "SPEC.json"
    spec.write_text(json.dumps({"id": "PRE-EARN-DRIFT-v1", "data": {"first_session": "2024-12-09",
                                                                     "last_session": "2026-06-30"}}) + "\n")
    digest = hashlib.sha256(spec.read_bytes()).hexdigest()
    sha = tmp_path / "SPEC.sha256"
    sha.write_text(f"{digest}  SPEC.json\n")
    monkeypatch.setattr(m, "SPEC", spec)
    monkeypatch.setattr(m, "SHA", sha)
    return m, digest


def _rows(digest, *, approval=True, trial=True, acquisition=True, other_hash=False):
    h = "0" * 64 if other_hash else digest
    rows = []
    if approval:
        rows.append({"event_type": "research_decision", "name": "PRE-EARN-DRIFT-v1-OWNER-APPROVAL", "spec_sha256": h})
    if trial:
        rows.append({"event_type": "experiment_registration", "strategy_id": "PRE-EARN-DRIFT-v1-T1-ALL", "spec_sha256": h})
    if acquisition:
        rows.append({"event_type": "dataset_acquisition_registration", "name": "DATA-MASSIVE-EDGAR-PRE-EARN-DRIFT-v1",
                     "payload": {"spec_sha256": h}})
    return rows


@pytest.mark.parametrize("missing, message", [("approval", "OWNER-APPROVAL"), ("trial", "T1-ALL"),
                                              ("acquisition", "DATA-MASSIVE-EDGAR")])
def test_refuses_when_any_record_is_missing(acq, missing, message):
    m, digest = acq
    with pytest.raises(SystemExit, match=message):
        m.gate(_rows(digest, **{missing: False}))


def test_refuses_on_other_spec_hash(acq):
    m, digest = acq
    with pytest.raises(SystemExit, match="spec hash"):
        m.gate(_rows(digest, other_hash=True))


def test_refuses_edited_spec(acq):
    m, digest = acq
    m.SPEC.write_text('{"id": "edited"}\n')
    with pytest.raises(SystemExit, match="hash differs"):
        m.gate(_rows(digest))


def test_passes_when_frozen_and_registered(acq):
    m, digest = acq
    assert m.gate(_rows(digest)) == (digest, date(2024, 12, 9), date(2026, 6, 30))


def test_window_past_june_2026_is_protected(acq):
    m, digest = acq
    data = json.loads(m.SPEC.read_text())
    data["data"]["last_session"] = "2026-07-01"
    m.SPEC.write_text(json.dumps(data) + "\n")
    new = hashlib.sha256(m.SPEC.read_bytes()).hexdigest()
    m.SHA.write_text(f"{new}  SPEC.json\n")
    with pytest.raises(m.protected.ProtectedWindow):
        m.gate(_rows(new))


def test_edgar_filings_after_last_session_are_stripped():
    m = _load("pre_earn_drift_acquire")
    recent = {"filingDate": ["2026-08-05", "2026-06-30", "2025-02-03"], "form": ["8-K", "8-K", "10-Q"],
              "items": ["2.02", "2.02", ""], "acceptanceDateTime": ["a", "b", "c"]}
    out = m.strip_submissions({"cik": "1", "sic": "3674", "tickers": ["NOW"], "filings": {"recent": recent}},
                              [], date(2026, 6, 30))
    assert out["recent"]["filingDate"] == ["2026-06-30", "2025-02-03"]
    assert out["recent"]["acceptanceDateTime"] == ["b", "c"]
    assert "tickers" not in out and out["sic"] == "3674"


def test_thin_session_stops_the_snapshot():
    m = _load("pre_earn_drift_acquire")
    with pytest.raises(SystemExit, match="tickers"):
        m.check_session({"resultsCount": 12}, date(2025, 3, 3))
    m.check_session({"resultsCount": 9000}, date(2025, 3, 3))


def test_calendar_matches_known_closures():
    from src.research.pre_earn_calendar import sessions
    days = sessions(date(2025, 1, 6), date(2025, 1, 10))
    assert date(2025, 1, 9) not in days and len(days) == 4
    with pytest.raises(ValueError):
        sessions(date(2026, 6, 1), date(2026, 7, 2))


def test_register_is_idempotent_and_refuses_other_hash(tmp_path, monkeypatch):
    f = _load("pre_earn_drift_freeze")
    spec = tmp_path / "S.json"
    spec.write_text(json.dumps({"question": "q", "data": {"index_option": "release", "last_session": "2026-06-30"}}))
    sha = tmp_path / "S.sha256"
    sha.write_text(hashlib.sha256(spec.read_bytes()).hexdigest() + "  S.json\n")
    monkeypatch.setattr(f, "SPEC", spec)
    monkeypatch.setattr(f, "SHA", sha)
    from src.research import experiment_registry as reg
    store: list[dict] = []

    def append(event):
        if any(r["event_id"] == event["event_id"] for r in store):
            return False
        store.append(event)
        return True

    def register_experiment(**kw):
        return append({"event_id": "reg-" + kw["strategy_id"], "event_type": "experiment_registration",
                       "strategy_id": kw["strategy_id"], "spec_sha256": kw["spec_sha256"]})

    monkeypatch.setattr(reg, "read_registry", lambda: list(store))
    monkeypatch.setattr(reg, "append_event", append)
    monkeypatch.setattr(reg, "register_experiment", register_experiment)
    with pytest.raises(SystemExit, match="approval"):
        f.register("ok")
    assert f.register("approve PRE-EARN-DRIFT v1 as frozen") == 0
    assert len(store) == 3
    assert f.register("approve PRE-EARN-DRIFT v1 as frozen") == 0
    assert len(store) == 3                                   # a rerun writes nothing new
    store[1]["spec_sha256"] = "f" * 64
    with pytest.raises(SystemExit, match="another spec hash"):
        f.register("approve PRE-EARN-DRIFT v1 as frozen")


# ------------------------------------------------------------------------------------------------ the runner's lock


@pytest.fixture()
def runner(tmp_path, monkeypatch):
    """The runner with run_v1/ (so its lock and any failure record) inside tmp_path and an in-memory registry; the
    real reports folder, registry and data are never touched."""
    from src.research import experiment_registry as reg
    run = _load("pre_earn_drift_run")
    monkeypatch.setattr(run, "OUT", tmp_path / "reports" / "run_v1")
    store: list[dict] = []

    def append(event):
        if any(r["event_id"] == event["event_id"] for r in store):
            return False
        store.append(event)
        return True

    monkeypatch.setattr(reg, "PATH", tmp_path / "registry_must_stay_unused.jsonl")
    monkeypatch.setattr(reg, "append_event", append)
    monkeypatch.setattr(reg, "read_registry", lambda: list(store))
    monkeypatch.setattr(run.engine, "load_raw_dir", lambda *a, **k: pytest.fail("a data file was read"))
    return run, store, reg


def test_a_second_runner_is_refused_before_the_gate_and_the_lock_dies_with_its_holder(runner, monkeypatch):
    run, store, reg = runner
    lock = run.lock_path()
    assert lock == run.OUT.with_name("run_v1.lock") and not lock.is_relative_to(run.OUT)    # beside run_v1/, never in it
    lock.parent.mkdir(parents=True)
    monkeypatch.setattr(run, "gate", lambda rows=None: pytest.fail("the gate ran while another runner held the lock"))
    monkeypatch.setattr(reg, "append_event", lambda event: pytest.fail("appended while another runner held the lock"))
    with lock.open("a") as first_runner:                       # the first runner, still running
        fcntl.flock(first_runner.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match="another pre_earn_drift_run is in progress"):
            run.run([])
    assert store == [] and not run.OUT.exists()

    def refusing_gate(rows=None):
        raise SystemExit("refused: test gate")

    monkeypatch.setattr(run, "gate", refusing_gate)
    for _ in range(2):          # the holder closed its file, and a refused start leaves nothing behind that blocks
        with pytest.raises(SystemExit, match="test gate"):
            run.run([])
    assert store == [] and not run.OUT.exists()


def test_a_run_folder_this_process_did_not_create_never_receives_its_failure_record(runner, monkeypatch, capsys):
    run, store, _ = runner
    ctx = {"spec_sha256": "s" * 64, "code_freeze_event_id": "freeze", "admission_event_id": "admission",
           "manifest_sha256": "m" * 64, "code_sha256": {}}

    def gate_then_another_process_creates_the_folder(rows=None):
        run.OUT.mkdir(parents=True)                             # after this process's gate passed
        return ctx

    monkeypatch.setattr(run, "gate", gate_then_another_process_creates_the_folder)
    with pytest.raises(FileExistsError):
        run.run([])
    assert [e["name"] for e in store] == [run.RUN_STARTED]       # the start is recorded: the run is consumed
    assert list(run.OUT.iterdir()) == []                         # nothing written into the folder it did not create
    beside = run.OUT.with_name(f"RUN_FAILED_{os.getpid()}.json")
    failed = json.loads(beside.read_text())
    assert failed["stage"] == "create_output" and failed["exception_class"] == "FileExistsError"
    err = capsys.readouterr().err
    assert "create_output" in err and "FileExistsError" in err and beside.name in err
    never = run.OUT.with_name("never_created")
    run.write_failure(never / "RUN_FAILED.json", "load_data", RuntimeError("boom"))
    assert not never.exists()                                    # write_failure never creates a folder
