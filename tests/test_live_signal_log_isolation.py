"""Regression: tests never append to the live ThesisIQ signal log (data/alerts/research_signals.jsonl).

On 2026-11-12 a full run appended a test row (MSFT, score 5.0, price 0.0, below_threshold) at 18:47:00 UTC.
test_research_scheduler started the real background scheduler during the regular session; its research batch kept
running in a daemon thread after the test returned, and one decision landed between two tests, when the per-test
redirect in tests/conftest.py was not in place. Each test below would have written the live log, or researched,
before the fix; each asserts the safe path before any write, so a regression fails without touching the record.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from src.research import research_scheduler as rs
from src.utils import alert_manager as am

LIVE_SIGNAL_LOG = Path(am.__file__).resolve().parents[2] / "data" / "alerts" / "research_signals.jsonl"
REPO_DATA = LIVE_SIGNAL_LOG.parents[1]


def _fingerprint(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def test_live_signal_log_unreachable_outside_a_tests_own_window(monkeypatch):
    """Drop this test's redirect, as happens between tests: the log still resolves to a temporary folder."""
    before = _fingerprint(LIVE_SIGNAL_LOG)
    monkeypatch.undo()

    assert am.SIGNAL_LOG_PATH != LIVE_SIGNAL_LOG
    assert not am.SIGNAL_LOG_PATH.resolve().is_relative_to(REPO_DATA), am.SIGNAL_LOG_PATH
    assert am.dry_run()

    am.record_signal_decision({"ticker": "ISOLATION-TEST", "decision": "below_threshold", "score": 0.0})
    assert "ISOLATION-TEST" in am.SIGNAL_LOG_PATH.read_text(encoding="utf-8")
    assert _fingerprint(LIVE_SIGNAL_LOG) == before


def test_scheduler_thread_started_by_a_test_never_researches(monkeypatch):
    """The 2026-11-12 path: scheduler enabled, regular session, nothing run yet. The thread must not research."""
    calls = []
    monkeypatch.setenv("THESIQ_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("THESIQ_SCHEDULER_MODE", "interval")
    monkeypatch.setattr(rs, "_in_regular_session", lambda now: True)
    monkeypatch.setattr(rs, "_last_run", None)
    monkeypatch.setattr("src.research.ticker_orchestrator.run_ticker_research", lambda sym, **kw: calls.append(sym) or {})

    assert rs.start_background_scheduler() is True
    thread = rs._thread
    try:
        time.sleep(0.5)
        assert thread.is_alive()
    finally:
        rs.stop_background_scheduler()

    assert not thread.is_alive()
    assert calls == []


def test_write_guard_blocks_every_kind_of_write_and_allows_reads(tmp_path):
    """The guard tests/conftest.py installs, exercised on a stand-in "live" folder."""
    import os
    import shutil
    import sqlite3
    import sys

    import conftest

    live = tmp_path / "live"
    (live / "sub").mkdir(parents=True)
    (live / "record.jsonl").write_text("row\n", encoding="utf-8")
    seen = []
    guard = conftest._guard_module.Guard([live], "enforce", lambda event, path: seen.append(event))
    sys.addaudithook(guard)  # audit hooks cannot be removed; it is switched off below
    try:
        attempts = {
            "append": lambda: open(live / "record.jsonl", "a"),
            "create": lambda: (live / "new.json").write_text("{}"),
            "mkdir": lambda: os.makedirs(live / "new_dir" / "x"),
            "replace": lambda: os.replace(tmp_path / "outside.txt", live / "moved.txt"),
            "remove": lambda: os.remove(live / "record.jsonl"),
            "rmtree": lambda: shutil.rmtree(live / "sub"),
            "sqlite": lambda: sqlite3.connect(live / "queue.sqlite"),
        }
        (tmp_path / "outside.txt").write_text("x")
        for name, attempt in attempts.items():
            try:
                attempt()
            except PermissionError:
                continue
            raise AssertionError(f"guard let a {name} through")
        assert (live / "record.jsonl").read_text(encoding="utf-8") == "row\n"
        os.makedirs(live / "sub", exist_ok=True)  # an existing folder is not a write
    finally:
        guard.active = False
    assert len(seen) == len(attempts)
    assert sorted(p.name for p in live.iterdir()) == ["record.jsonl", "sub"]


def test_runtime_path_moves_only_when_configured(monkeypatch, tmp_path):
    from src.app import storage

    monkeypatch.delenv("THESIQ_REPORTS_DIR", raising=False)
    assert storage.runtime_path("reports/backtests/AMD") == Path("reports/backtests/AMD")
    monkeypatch.setenv("THESIQ_REPORTS_DIR", str(tmp_path / "r"))
    assert storage.runtime_path("reports/backtests/AMD") == tmp_path / "r" / "backtests" / "AMD"
    assert storage.runtime_path(storage.ROOT / "reports" / "x.json") == tmp_path / "r" / "x.json"
    assert storage.runtime_path("templates/x.html") == Path("templates/x.html")


SUBSET = (
    "tests/test_research_scheduler.py",
    "tests/test_research_signal_pipeline.py",
    "tests/test_journal_scoring.py",
    "tests/qqq/test_qqq_orchestrator.py",
    "tests/ticker/test_ticker_analysts.py",
)


def test_representative_subset_leaves_live_records_byte_identical(tmp_path):
    """Run the tests that once wrote the live signal log, journal and research files in a child pytest.

    The live signal log, its annotations, the dedupe file and the forecast journal must be byte-identical afterwards.
    The child inherits the write guard, so any attempt it makes is also reported against this test.
    """
    import os
    import subprocess
    import sys

    from conftest import fingerprint_live_records

    repo = LIVE_SIGNAL_LOG.parents[2]
    before = fingerprint_live_records()
    child = subprocess.run(
        [sys.executable, "-m", "pytest", *SUBSET, "-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'child'}"],
        cwd=repo, env=dict(os.environ), capture_output=True, text=True, timeout=600,
    )
    assert " passed" in child.stdout, child.stdout[-2000:] + child.stderr[-2000:]
    assert fingerprint_live_records() == before
