"""Repository-wide test safety net: tests never post anywhere and never change the live record.

Before this file, tests appended fixture prices to data/research/companies/AMD/scenario_history.jsonl and deleted the
live alert dedupe file. On 2026-11-12 a full run wrote 143 live files under data/, reports/ and logs/, including one
MSFT row in data/alerts/research_signals.jsonl (18:47:00 UTC, score 5.0, price 0.0) from the background research
scheduler that test_research_scheduler started: its batch kept running after the test returned.

Every test session now runs with four protections.

1. Overlay. data/, reports/ and logs/ are cloned copy-on-write (APFS `cp -c`, about 3 s) into a temporary folder.
   Module-level data/ and logs/ path constants of src.*, configs.* and main are pointed at the clone as each module is
   imported, and THESIQ_DATA_DIR / THESIQ_REPORTS_DIR / THESIQ_LOGS_DIR name it. reports/ constants are left alone
   (frozen evidence; research code derives repository-relative paths and self-hashing plans from them), so a test
   write under reports/ is caught by the guard below. Tests read the same contents as the live tree. Python subprocesses get the same overlay (tests/_write_guard/sitecustomize.py). Off macOS
   only the tracked files are copied.
2. Write guard. Any write under the real data/, reports/, logs/ or the tracked Automator bundles
   (scripts/mac/automator/workflows/) is blocked and fails the test that made it, in this process and in Python
   subprocesses. A write outside any test fails the session.
3. Per-test records. The alert dedupe file, signal log, its annotations, the forecast journal, outcomes and accuracy,
   and scenario histories get a fresh temporary folder per test. THESISIQ_ALERTS_DRY_RUN=1 (read from
   alert_manager.DRY_RUN_ENV; until 2026-11-12 this file set a misspelt THESIQ_ALERTS_DRY_RUN, so dry-run was never
   on) and the alert module loads no .env. A test that wants a mocked send clears the variable.
4. Inert background loops. Threads started by research_scheduler.start_background_scheduler() and
   futures_controller.start() stay alive and stop on request, but never research or run a queued job. The
   functions themselves stay real (futures_controller.loop is called directly by its recovery tests).

Finally, the live signal log, its annotations, the dedupe file and the forecast journal must be byte-identical
at the end of the session, or the session fails.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
REPO_DATA = (REPO / "data").resolve()
GUARDED_ROOTS = tuple((REPO / name).resolve() for name in ("data", "reports", "logs", "scripts/mac/automator/workflows"))
_GUARD_DIR = Path(__file__).resolve().parent / "_write_guard"
_GUARD_MODE = os.environ.get("THESISIQ_TEST_WRITE_GUARD", "enforce")


def _load_guard_module():
    existing = sys.modules.get("sitecustomize")
    if existing is not None and hasattr(existing, "Guard"):
        return existing  # a test-spawned pytest: guard and overlay already come from its environment
    spec = importlib.util.spec_from_file_location("_thesisiq_write_guard", _GUARD_DIR / "sitecustomize.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_guard_module = _load_guard_module()

# ---------------------------------------------------------------- 1. overlay


def _clone_live_tree(root: Path) -> None:
    """Copy-on-write clone of data/, reports/ and logs/ into `root`; tracked files only where cloning is unavailable."""
    names = [n for n in ("data", "reports", "logs") if (REPO / n).is_dir()]
    # data/futures and data/historical (licensed provider bars, the sealed holdout's partitions, the C1 ledger) are never
    # copied: they are read in place through their bindings and the write guard protects them.
    skip = {"futures", "historical"}
    sources = [n for n in names if n != "data"] + [f"data/{c.name}" for c in sorted((REPO / "data").iterdir())
                                                     if c.name not in skip] if "data" in names else names
    if sys.platform == "darwin" and names:
        (root / "data").mkdir(parents=True, exist_ok=True)
        for src in sources:
            dest = root / Path(src).parent if "/" in src else root
            subprocess.run(["cp", "-cR", src, str(dest)], cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not all((root / n).is_dir() for n in names):
        listed = subprocess.run(["git", "ls-files", "-z", "--", *names], cwd=REPO, capture_output=True)
        for rel in filter(None, listed.stdout.decode().split("\0")):
            if rel.startswith(("data/futures/", "data/historical/")):
                continue
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copy2(REPO / rel, target)
    for n in ("data", "reports", "logs"):
        (root / n).mkdir(exist_ok=True)


if _guard_module.SUBPROCESS_OVERLAY is not None:
    _OVERLAY = _guard_module.SUBPROCESS_OVERLAY
    _OWNS_OVERLAY = False
else:
    _overlay_root = Path(tempfile.mkdtemp(prefix="thesisiq-test-overlay-"))
    _clone_live_tree(_overlay_root)
    _OVERLAY = _guard_module.Overlay(REPO, _overlay_root).install()
    _OWNS_OVERLAY = True
OVERLAY_ROOT = Path(_OVERLAY.root)
OVERLAY_DATA = OVERLAY_ROOT / "data"
os.environ["THESISIQ_TEST_OVERLAY_REPO"] = str(REPO)
os.environ["THESISIQ_TEST_OVERLAY"] = str(OVERLAY_ROOT)
os.environ["THESIQ_DATA_DIR"] = str(OVERLAY_ROOT / "data")
os.environ["THESIQ_REPORTS_DIR"] = str(OVERLAY_ROOT / "reports")
os.environ["THESIQ_LOGS_DIR"] = str(OVERLAY_ROOT / "logs")

# ---------------------------------------------------------------- 2. write guard

_WHERE = {"node": "<collection>"}
_VIOLATIONS: list[dict] = []


def _record_violation(event: str, target: str) -> None:
    _VIOLATIONS.append({"where": _WHERE["node"], "thread": threading.current_thread().name, "event": event,
                        "path": target, "process": "pytest"})


_GUARD = _guard_module.Guard(GUARDED_ROOTS, _GUARD_MODE, _record_violation)
sys.addaudithook(_GUARD)

_fd, _child_log_name = tempfile.mkstemp(prefix="thesisiq-write-guard-", suffix=".jsonl")
os.close(_fd)
_CHILD_LOG = Path(_child_log_name)
_child_log_offset = 0
os.environ["THESISIQ_TEST_WRITE_GUARD_ROOTS"] = os.pathsep.join(str(root) for root in GUARDED_ROOTS)
os.environ["THESISIQ_TEST_WRITE_GUARD_LOG"] = str(_CHILD_LOG)
os.environ["THESISIQ_TEST_WRITE_GUARD"] = _GUARD_MODE
os.environ["PYTHONPATH"] = os.pathsep.join([str(_GUARD_DIR)] + [p for p in [os.environ.get("PYTHONPATH")] if p])


def _drain_subprocess_log(where: str) -> None:
    """Attribute writes that subprocesses attempted since the last check to `where`."""
    global _child_log_offset
    try:
        with _CHILD_LOG.open("r", encoding="utf-8") as fh:
            fh.seek(_child_log_offset)
            text = fh.read()
            _child_log_offset = fh.tell()
    except OSError:
        return
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        _VIOLATIONS.append({"where": where, "thread": row.get("thread"), "event": row.get("event"),
                            "path": row.get("path"), "process": " ".join(map(str, row.get("argv") or []))[:160]})


def _describe(violations: list[dict]) -> str:
    rows = [f"  {v['event']:<16} {v['path']}  (thread {v['thread']}, {v['process']})" for v in violations[:25]]
    more = len(violations) - len(rows)
    return "\n".join(rows + ([f"  ... and {more} more"] if more > 0 else []))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    _WHERE["node"] = item.nodeid
    yield
    _WHERE["node"] = f"<between tests, after {item.nodeid}>"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    if call.when != "teardown":
        return
    _drain_subprocess_log(item.nodeid)
    hits = [v for v in _VIOLATIONS if v["where"] == item.nodeid]
    if hits and _GUARD_MODE == "enforce":
        report = outcome.get_result()
        report.outcome = "failed"
        report.longrepr = (f"{item.nodeid} tried to write live files under data/, reports/ or logs/ (blocked by "
                           f"tests/conftest.py; build the path from a module constant or a temporary folder):\n"
                           + _describe(hits))


# Live records whose bytes must be identical before and after a test session.
LIVE_RECORDS = tuple(REPO / rel for rel in (
    "data/alerts/research_signals.jsonl",
    "data/alerts/research_signals_annotations.jsonl",
    "data/alerts/high_conviction_dedupe.json",
    "data/journal/validation_scores.jsonl",
    "data/journal/validation_outcomes.jsonl",
    "data/journal/validation_accuracy.json",
))


def fingerprint_live_records() -> dict:
    return {str(path.relative_to(REPO)): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            for path in LIVE_RECORDS}


_LIVE_RECORDS_AT_START = fingerprint_live_records()


def pytest_sessionfinish(session, exitstatus):
    _GUARD.active = False
    _drain_subprocess_log(_WHERE["node"])
    report_path = os.environ.get("THESISIQ_TEST_WRITE_GUARD_REPORT")
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(v) + "\n" for v in _VIOLATIONS)
    problems = []
    outside = [v for v in _VIOLATIONS if v["where"].startswith("<")]
    if outside and _GUARD_MODE == "enforce":
        problems.append("Live-file writes outside any single test (background thread or collection):\n" + _describe(outside))
    changed = [k for k, v in fingerprint_live_records().items() if v != _LIVE_RECORDS_AT_START[k]]
    if changed:
        problems.append("Live records changed during this test session (a test, or a scheduled job running at the same "
                        "time; compare their newest rows with the run time):\n" + "\n".join(f"  {k}" for k in changed))
    if problems:
        terminal = session.config.pluginmanager.get_plugin("terminalreporter")
        for text in problems:
            if terminal is not None:
                terminal.write_line(text, red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    _CHILD_LOG.unlink(missing_ok=True)
    if _OWNS_OVERLAY:
        shutil.rmtree(OVERLAY_ROOT, ignore_errors=True)


# ---------------------------------------------------------------- 3. per-test records


def _inside(path: Path, root: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(Path(root).resolve())
    except OSError:
        return True


def _inside_repo_data(path: Path) -> bool:
    return _inside(path, REPO_DATA) or _inside(path, OVERLAY_DATA)


def _redirect_live_files(mp: pytest.MonkeyPatch, sandbox: Path) -> None:
    """Point the live-record paths at `sandbox`. The journal and scenario histories keep a test's own temporary paths."""
    from src.utils import alert_manager as am

    mp.setenv(am.DRY_RUN_ENV, "1")
    mp.setattr(am, "_DEDUPE_PATH", sandbox / "alerts" / "high_conviction_dedupe.json")
    mp.setattr(am, "SIGNAL_LOG_PATH", sandbox / "alerts" / "research_signals.jsonl")
    mp.setattr(am, "ACCURACY_PATH", sandbox / "journal" / "validation_accuracy.json")
    mp.setattr(am, "_ensure_env", lambda: None)
    mp.setattr(am, "_dedupe_memory", {})

    from src.learning import journal_scoring as js

    if _inside_repo_data(js.VALIDATION_JSONL):
        mp.setattr(js, "JOURNAL_ROOT", sandbox / "journal")
        mp.setattr(js, "VALIDATION_JSONL", sandbox / "journal" / "validation_scores.jsonl")

    from src.learning import validation_outcomes as vo

    mp.setattr(vo, "OUTCOMES_JSONL", sandbox / "journal" / "validation_outcomes.jsonl")
    mp.setattr(vo, "ACCURACY_JSON", sandbox / "journal" / "validation_accuracy.json")
    mp.setattr(vo, "WEEKLY_STATE", sandbox / "alerts" / "weekly_accuracy_state.json")

    from src.research import board_sync as bs

    # board_sync merges every analysed ticker into the live research board export (reports/ is not overlaid); until
    # 2026-11-12 the analyst-network tests rewrote that live file with fixture records.
    mp.setattr(bs, "REPORTS", sandbox / "reports")

    from src.research import scenario_history as sh

    real_history_path = getattr(sh._history_path, "real", sh._history_path)

    def _safe_history_path(ticker: str) -> Path:
        path = real_history_path(ticker)
        return sandbox / "companies" / str(ticker).upper() / path.name if _inside_repo_data(path) else path

    _safe_history_path.real = real_history_path
    mp.setattr(sh, "_history_path", _safe_history_path)


# ---------------------------------------------------------------- 4. inert background loops


def _inert_scheduler_loop() -> None:
    """Stand-in for research_scheduler._scheduler_loop: alive until stopped, never researches."""
    from src.research import research_scheduler as rs

    rs._stop_event.wait()


def _inert_controller_loop() -> None:
    """Body of the stand-in controller thread: alive until stopped, never runs a queued job."""
    from src.research import futures_controller as fc

    fc.STOP.wait()


def _inert_controller_start() -> None:
    """Stand-in for futures_controller.start: the background thread is inert. fc.loop itself stays real, so tests
    that call it directly (restart recovery, budget charge) still exercise the real code on their isolated store."""
    from src.research import futures_controller as fc

    if fc.THREAD and fc.THREAD.is_alive():
        return
    fc.STOP.clear()
    fc.THREAD = threading.Thread(target=_inert_controller_loop, name="mnq-research-controller", daemon=True)
    fc.THREAD.start()


@pytest.fixture(scope="session", autouse=True)
def _session_safety():
    mp = pytest.MonkeyPatch()
    from src.utils import alert_manager as am

    mp.setenv(am.DRY_RUN_ENV, "1")
    mp.setattr(am, "_ensure_env", lambda: None)

    from src.research import futures_controller as fc
    from src.research import research_scheduler as rs

    mp.setattr(rs, "_scheduler_loop", _inert_scheduler_loop)
    mp.setattr(fc, "start", _inert_controller_start)
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _isolate_live_research_files(_session_safety, tmp_path_factory, monkeypatch):
    _redirect_live_files(monkeypatch, tmp_path_factory.mktemp("live-files"))
    yield

# Desk risk tests run against a frozen copy of the Desk risk config (the $5 / $50 values they were written for), so the
# owner's live limits in configs/desk_risk_v1.json can change without rewriting behavioural tests. Set before any test
# module imports src.desk.risk. tests/test_desk_risk_live_config.py checks the owner's live file itself.
import os as _os
from pathlib import Path as _Path
_os.environ.setdefault("ARCA_DESK_RISK_CONFIG", str(_Path(__file__).resolve().parent / "fixtures" / "desk_risk_pinned_for_tests.json"))


# Public edition: tests listed in private_evidence_tests.txt need the unpublished research record. Skip them by name, visibly.
_PRIVATE_EVIDENCE = _Path(__file__).with_name("private_evidence_tests.txt")


def pytest_collection_modifyitems(config, items):
    if not _PRIVATE_EVIDENCE.exists():
        return
    names = {l.strip() for l in _PRIVATE_EVIDENCE.read_text().splitlines() if l.strip() and not l.startswith("#")}
    mark = pytest.mark.skip(reason="public edition: needs the private research record (tests/private_evidence_tests.txt)")
    for item in items:
        if item.nodeid in names:
            item.add_marker(mark)
