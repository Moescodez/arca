"""ALPHA-SCAN v2: pin the engine, admission, code-freeze, runner, shared-module and test hashes before the single run.
Opens no data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_code_freeze.py            # dry run: map + readiness
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_code_freeze.py --record   # main session only

--record appends one research_decision, ALPHA-SCAN-v2-CODE-FREEZE, with the spec hash, the code_sha256 map of
alpha_scan_v2.CODE_FILES, the Python, NumPy and platform versions (NumPy does not promise the same random streams
across versions), the id of the ALPHA-SCAN-v2-ADMISSION-PASSED decision it relies on and the git commit that holds
exactly the pinned bytes. Every check comes first:
- SPEC_ALPHA_SCAN_v2.json matches its recorded sha256;
- ALPHA-SCAN-v2-OWNER-APPROVAL and the trial registration carry that hash;
- no run output and no ALPHA-SCAN-v2-RUN-STARTED row exist, and no CODE-FREEZE with another map or spec hash exists;
- the PRE-EARN receipt manifest is unique, and the frozen spec's data binding, window, alpha and parameters agree with
  it and with the engine;
- an ADMISSION-PASSED exists for that manifest whose code map equals the current files, and the frozen spec names it;
- that ADMISSION-PASSED was recorded under the Python and NumPy versions running now (spec §9 C7);
- every CODE_FILE is tracked by git, has no staged, unstaged or untracked change, and is committed at HEAD with exactly
  the pinned bytes (committing them needs the owner's approval).
Recording the same map twice writes nothing. The runner refuses unless this decision matches the code on disk. The dry
run reads the registry and asks git only.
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

from src.research import alpha_scan_v2 as engine  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402

CODE_ROOT = ROOT
DOC = ROOT / "docs" / "research" / "alpha_scan"
SPEC = DOC / "SPEC_ALPHA_SCAN_v2.json"
SHA = DOC / "SPEC_ALPHA_SCAN_v2.sha256"
PE_SPEC = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.json"
PE_SHA = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.sha256"
OUT = ROOT / "reports" / "research" / "alpha_scan_v2" / "run_v1"
GIT_TIMEOUT_S = 120


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    """One read-only git command (no optional index lock, no file-system monitor); None if git cannot run."""
    try:
        return subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                              capture_output=True, timeout=GIT_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def git_state(root: Path, files: tuple[str, ...], code: dict) -> dict:
    """HEAD and whether every file is tracked, unchanged and committed at HEAD with the pinned bytes. Read-only."""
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
    code = engine.code_sha256(CODE_ROOT)
    return {"spec_sha256": digest, "code_sha256": code, **gates.runtime(),
            "git": git_state(CODE_ROOT, engine.CODE_FILES, code)}


def freeze_event(digest: str, code: dict, note: str, admission_event_id: str, git_commit: str) -> dict:
    payload = {"spec_sha256": digest, "code_sha256": code, "trial": engine.TRIAL, "sleeve": "A",
               "engine": engine.ENGINE_VERSION,
               "admission_event_id": admission_event_id, **gates.runtime(),
               "git_commit": git_commit, "code_files_tracked_clean": True,
               "note": note or "engine built and tested on synthetic data only; one run follows"}
    return {"event_id": gates.canonical_sha({"event": "research_decision", "name": engine.CODE_FREEZE, "spec": digest,
                                             "code": code}),
            "event_type": "research_decision", "name": engine.CODE_FREEZE, "strategy_id": engine.STUDY,
            "spec_sha256": digest, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "CODE_FROZEN", "payload": payload, "payload_sha256": gates.canonical_sha(payload),
            "source": "scripts/research/alpha_scan_v2_code_freeze.py", "broker_execution_enabled": False}


def prepare(rows: list[dict], note: str = "") -> dict | None:
    """Every check --record makes. Returns the event to append, None if this map is already frozen, or raises
    SystemExit with the refusal."""
    p = plan()
    digest, code = p["spec_sha256"], p["code_sha256"]
    _, spec = gates.frozen_spec(SPEC, SHA)
    engine.require_registrations(rows, digest)
    if OUT.exists():
        raise SystemExit("refused: a run output exists; the code cannot be frozen after the run")
    if engine.named(rows, engine.RUN_STARTED, None):
        raise SystemExit(f"refused: a {engine.RUN_STARTED} row exists; the code cannot be frozen after the run started")
    existing = engine.named(rows, engine.CODE_FREEZE)
    if any((r.get("payload") or {}).get("code_sha256") != code or r.get("spec_sha256") != digest for r in existing):
        raise SystemExit(f"refused: a {engine.CODE_FREEZE} with another code map or spec hash exists; a change needs "
                         "a new version")
    if existing:
        return None
    pe_digest, _ = gates.frozen_spec(PE_SPEC, PE_SHA)
    manifest = gates.receipt_manifest(rows, pe_digest)
    engine.check_spec(spec, pe_digest, manifest)
    admission = engine.matching_admission(rows, manifest, code)
    if admission is None:
        raise SystemExit(f"refused: no {engine.ADMISSION_PASSED} for the receipt manifest with the current code map; "
                         "run scripts/research/alpha_scan_v2_admission.py --record first")
    if (spec.get("admission") or {}).get("event_id") != admission.get("event_id"):
        raise SystemExit(f"refused: the frozen spec names another admission event than the matching "
                         f"{engine.ADMISSION_PASSED}")
    adm, now = admission.get("payload") or {}, gates.runtime()
    for key in ("python_version", "numpy_version"):
        if adm.get(key) is None or adm.get(key) != now[key]:
            raise SystemExit(f"refused: {key} differs from {engine.ADMISSION_PASSED} (admitted {adm.get(key)!r}, "
                             f"now {now[key]!r}); the admission, the freeze and the run need one runtime")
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
        print(engine.CODE_FREEZE, "already recorded with this map")
        return 0
    if not registry.append_event(event):
        raise SystemExit(f"{engine.CODE_FREEZE} was not written")
    print(engine.CODE_FREEZE, "recorded")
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
            print(f"ready: {engine.CODE_FREEZE} is already recorded with this map; --record would write nothing")
        else:
            print(f"ready: --record would append {engine.CODE_FREEZE} naming admission event "
                  f"{event['payload']['admission_event_id']} and git commit {event['payload']['git_commit']}")
    print("dry run: nothing written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
