"""PRE-EARN-DRIFT v1: pin the engine, runner, admission, calendar, gate and test hashes before the single run. Opens no
data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_code_freeze.py            # dry run: map + readiness
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pre_earn_drift_code_freeze.py --record   # main session only

--record appends one research_decision, PRE-EARN-DRIFT-v1-CODE-FREEZE, with the spec hash, the code_sha256 map of
pre_earn_drift.CODE_FILES, the Python, NumPy and platform versions (NumPy does not promise the same random streams
across versions), the id of the PRE-EARN-DRIFT-v1-ADMISSION-PASSED decision it relies on and the git commit that holds
exactly the pinned bytes. It checks everything first: the spec matches its recorded sha256; the owner approval, the T1
registration and the acquisition registration carry that hash; no run output and no PRE-EARN-DRIFT-v1-RUN-STARTED row
exist; no CODE-FREEZE with another map exists (a code change after the freeze is a new version, not an edit); an
ADMISSION-PASSED exists for the acquisition receipt's manifest whose engine, admission-code and calendar hashes equal
the current files (the admission pass runs before the freeze); and every CODE_FILE is tracked by git, has no
uncommitted change and is committed at HEAD with exactly the pinned bytes, so the frozen code can always be rebuilt
from the repository (committing them needs the owner's approval). Recording the same map twice writes nothing. The
runner refuses unless this decision matches the code on disk. The dry run reads the registry and asks git only, to
report whether --record would be accepted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import pre_earn_drift as engine  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402

DOC = ROOT / "docs" / "research" / "pre_earn"
SPEC = DOC / "SPEC_PRE_EARN_DRIFT_v1.json"
SHA = DOC / "SPEC_PRE_EARN_DRIFT_v1.sha256"
OUT = ROOT / "reports" / "research" / "pre_earn_drift_v1" / "run_v1"
TRIAL = engine.TRIAL
APPROVAL = gates.APPROVAL
CODE_FREEZE = gates.CODE_FREEZE
ADMISSION_PASSED = gates.ADMISSION_PASSED
RUN_STARTED = gates.RUN_STARTED
GIT_TIMEOUT_S = 120


def _h(value) -> str:
    return gates.canonical_sha(value)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    """One read-only git command (no optional index lock, no file-system monitor); None if git cannot run."""
    try:
        return subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                              capture_output=True, timeout=GIT_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def git_state(root: Path, files: tuple[str, ...], code: dict) -> dict:
    """HEAD and whether every file is tracked, has no staged, unstaged or untracked change, and is committed at HEAD
    with the bytes whose sha256 `code` pins. Read-only; reports paths, never file contents."""
    head = _git(root, "rev-parse", "--verify", "HEAD")
    commit = head.stdout.decode().strip() if head is not None and head.returncode == 0 else None
    listed = _git(root, "ls-files", "-z", "--", *files)
    tracked = set(listed.stdout.decode().split("\0")) if listed is not None and listed.returncode == 0 else set()
    status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *files)
    if status is not None and status.returncode == 0:
        changed = sorted({entry[3:] for entry in status.stdout.decode().split("\0") if len(entry) > 3})
    else:
        changed = sorted(files)
    differ = []
    for path in files:
        blob = _git(root, "cat-file", "blob", f"HEAD:{path}") if commit else None
        if blob is None or blob.returncode != 0 or hashlib.sha256(blob.stdout).hexdigest() != code.get(path):
            differ.append(path)
    untracked = sorted(p for p in files if p not in tracked)
    clean = commit is not None and not untracked and not changed and not differ
    return {"git_commit": commit, "code_files_tracked_clean": clean, "untracked": untracked,
            "uncommitted_changes": changed, "committed_bytes_differ": differ}


def plan() -> dict:
    digest, _ = gates.frozen_spec(SPEC, SHA)
    code = engine.code_sha256(ROOT)
    return {"spec_sha256": digest, "code_sha256": code, **gates.runtime(),
            "git": git_state(ROOT, engine.CODE_FILES, code)}


def freeze_event(digest: str, code: dict, note: str, admission_event_id: str, git_commit: str) -> dict:
    payload = {"spec_sha256": digest, "code_sha256": code, "trial": TRIAL, "engine": engine.ENGINE_VERSION,
               "admission_event_id": admission_event_id, **gates.runtime(),
               "git_commit": git_commit, "code_files_tracked_clean": True,
               "note": note or "engine built and tested on synthetic data only; one run follows"}
    return {"event_id": _h({"event": "research_decision", "name": CODE_FREEZE, "spec": digest, "code": code}),
            "event_type": "research_decision", "name": CODE_FREEZE, "strategy_id": engine.STUDY, "spec_sha256": digest,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": "CODE_FROZEN",
            "payload": payload, "payload_sha256": _h(payload),
            "source": "scripts/research/pre_earn_drift_code_freeze.py", "broker_execution_enabled": False}


def prepare(rows: list[dict], note: str = "") -> dict | None:
    """Every check --record makes. Returns the event to append, None if this map is already frozen, or raises
    SystemExit with the refusal."""
    p = plan()
    digest, code = p["spec_sha256"], p["code_sha256"]
    gates.require_registrations(rows, digest)
    if OUT.exists():
        raise SystemExit("refused: a run output exists; the code cannot be frozen after the run")
    if gates.named(rows, RUN_STARTED, None):
        raise SystemExit(f"refused: a {RUN_STARTED} row exists; the code cannot be frozen after the run started")
    existing = gates.named(rows, CODE_FREEZE)
    if any((r.get("payload") or {}).get("code_sha256") != code or r.get("spec_sha256") != digest for r in existing):
        raise SystemExit(f"refused: a {CODE_FREEZE} with another code map or spec hash exists; a change needs v2")
    if existing:
        return None
    manifest = gates.receipt_manifest(rows, digest)
    admission = gates.matching_admission(rows, digest, manifest, code)
    if admission is None:
        raise SystemExit(f"refused: no {ADMISSION_PASSED} for the receipt manifest with the current engine, admission "
                         "code and calendar; run scripts/research/pre_earn_drift_admission.py --record first")
    git = p["git"]
    if not git["code_files_tracked_clean"]:
        raise SystemExit(f"refused: the CODE_FILES are not all committed at HEAD with the pinned bytes (untracked "
                         f"{len(git['untracked'])}, uncommitted changes {len(git['uncommitted_changes'])}, committed "
                         f"bytes differ {len(git['committed_bytes_differ'])}); commit them (owner approval) first")
    return freeze_event(digest, code, note, admission["event_id"], git["git_commit"])


def record(rows: list[dict] | None = None, note: str = "") -> int:
    from src.research import experiment_registry as registry
    rows = registry.read_registry() if rows is None else rows
    event = prepare(rows, note)
    if event is None:
        print(CODE_FREEZE, "already recorded with this map")
        return 0
    if not registry.append_event(event):
        raise SystemExit(f"{CODE_FREEZE} was not written")
    print(CODE_FREEZE, "recorded")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true", help="append the CODE-FREEZE decision (main session only)")
    ap.add_argument("--note", default="")
    args = ap.parse_args()
    if args.record:
        return record(note=args.note)
    print(json.dumps(plan(), indent=1))
    from src.research import experiment_registry as registry
    try:
        event = prepare(registry.read_registry(), args.note)
    except SystemExit as refusal:
        print(f"not ready: --record would refuse ({refusal})")
    else:
        if event is None:
            print(f"ready: {CODE_FREEZE} is already recorded with this map; --record would write nothing")
        else:
            print(f"ready: --record would append {CODE_FREEZE} naming admission event "
                  f"{event['payload']['admission_event_id']} and git commit {event['payload']['git_commit']}")
    print("dry run: nothing written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
