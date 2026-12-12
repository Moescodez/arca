"""AUD-02 guard: serialised registry appends on temporary registries only. The real registry is never touched."""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import src.research._registry_guard as guard
from src.research import experiment_registry as registry

ROOT = Path(__file__).resolve().parents[1]
PINNED_SHA = "c8d266ececdb3f68b1de8d6054e54877125de1dd23750fbe3ca99f71daf66cc2"


def test_pinned_module_is_byte_identical_and_guard_is_installed():
    assert hashlib.sha256((ROOT / "src/research/experiment_registry.py").read_bytes()).hexdigest() == PINNED_SHA
    assert registry.append_event.registry_guard is True
    from src.backtest import tradingview_orb15_register as by_name   # binds `append_event` by name at import
    assert by_name.append_event is registry.append_event


def test_rows_are_byte_identical_to_the_unguarded_writer(tmp_path, monkeypatch):
    events = [{"event_id": f"e{i}", "event_type": "test", "value": i} for i in range(5)]
    outputs = []
    for name, writer in (("guarded", registry.append_event), ("original", registry.append_event.__wrapped__)):
        monkeypatch.setattr(registry, "PATH", tmp_path / f"{name}.jsonl")
        assert all(writer(e) for e in events)
        assert not writer(events[0])                                   # duplicate refused either way
        outputs.append(registry.PATH.read_bytes())
    assert outputs[0] == outputs[1]


WORKER = textwrap.dedent("""
    import sys, time
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    from src.research import experiment_registry as r
    r.PATH = Path(sys.argv[2])
    writer = r.append_event if sys.argv[5] == "guarded" else r.append_event.__wrapped__
    while not Path(sys.argv[3]).exists():
        time.sleep(0.001)
    for i in range(int(sys.argv[4])):
        writer({"event_id": sys.argv[6] + str(i), "event_type": "race"})
""")


def race(tmp_path, mode, workers=4, per_worker=25, same_ids=False):
    path, start = tmp_path / f"{mode}.jsonl", tmp_path / f"{mode}.go"
    procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(ROOT), str(path), str(start), str(per_worker), mode,
                               "dup-" if same_ids else f"w{w}-"], stderr=subprocess.PIPE) for w in range(workers)]
    time.sleep(1.0)
    start.touch()
    errors = [p.communicate(timeout=120)[1].decode() for p in procs]
    return path, errors


def test_concurrent_processes_keep_one_valid_chain(tmp_path, monkeypatch):
    path, errors = race(tmp_path, "guarded")
    assert errors == [""] * 4
    monkeypatch.setattr(registry, "PATH", path)
    rows = registry.read_registry()                                     # raises if the chain forked
    assert len(rows) == 100 and len({r["event_id"] for r in rows}) == 100


def test_concurrent_duplicate_ids_append_exactly_once(tmp_path, monkeypatch):
    path, errors = race(tmp_path, "guarded", workers=3, per_worker=10, same_ids=True)
    assert errors == [""] * 3
    monkeypatch.setattr(registry, "PATH", path)
    assert len(registry.read_registry()) == 10


def test_torn_tail_is_refused_and_left_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    registry.append_event({"event_id": "a"})
    registry.PATH.write_bytes(registry.PATH.read_bytes().rstrip(b"\n"))   # simulate a cut-off final write
    before = registry.PATH.read_bytes()
    with pytest.raises(guard.RegistryTornTail):
        registry.append_event({"event_id": "b"})
    assert registry.PATH.read_bytes() == before


def test_lock_timeout_appends_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    monkeypatch.setattr(guard, "LOCK_TIMEOUT_S", 0.2)
    registry.append_event({"event_id": "a"})
    before = registry.PATH.read_bytes()
    with open(registry.PATH.with_name("registry.jsonl.lock"), "a+") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)                              # another writer holds the lock
        with pytest.raises(TimeoutError):
            registry.append_event({"event_id": "b"})
    assert registry.PATH.read_bytes() == before
