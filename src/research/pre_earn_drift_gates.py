"""PRE-EARN-DRIFT v1: registry and snapshot checks shared by the admission pass, the code freeze and the runner.

Pure functions over registry rows (lists of dicts) and file hashes. Nothing here appends to the registry or parses a
data file: callers read the rows, call these checks (each raises SystemExit with the refusal) and decide what to
record. Registry names are fixed; another registered audit gates on APPROVAL, CODE_FREEZE, ACQ and its receipt.
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
from pathlib import Path

STUDY = "PRE-EARN-DRIFT-v1"
TRIAL = "PRE-EARN-DRIFT-v1-T1-ALL"
APPROVAL = "PRE-EARN-DRIFT-v1-OWNER-APPROVAL"
ACQ = "DATA-MASSIVE-EDGAR-PRE-EARN-DRIFT-v1"
CODE_FREEZE = "PRE-EARN-DRIFT-v1-CODE-FREEZE"
ADMISSION_PASSED = "PRE-EARN-DRIFT-v1-ADMISSION-PASSED"
RUN_STARTED = "PRE-EARN-DRIFT-v1-RUN-STARTED"
ENGINE_FILE = "src/research/pre_earn_drift.py"
CALENDAR_FILE = "src/research/pre_earn_calendar.py"
ADMISSION_FILE = "scripts/research/pre_earn_drift_admission.py"
# ADMISSION-PASSED payload key -> the CODE_FILES entry it pins
ADMISSION_PINS = {"engine_sha256": ENGINE_FILE, "admission_code_sha256": ADMISSION_FILE,
                  "calendar_sha256": CALENDAR_FILE}
_DECIMAL = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?\d+[eE][-+]?\d+|\b(?:nan|inf)\b", re.IGNORECASE)


def safe_message(exc: BaseException, limit: int = 300) -> str:
    """Exception text with every decimal number masked ('#') and truncated, so no return or price value survives."""
    return _DECIMAL.sub("#", str(exc))[:limit]


def sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_sha(value) -> str:
    """sha256 of canonical JSON (sorted keys, no spaces), as used for event ids and payload hashes."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def runtime() -> dict:
    """Interpreter and NumPy versions: Generator.choice streams are not guaranteed across NumPy versions (F5)."""
    import numpy
    return {"python_version": platform.python_version(), "numpy_version": numpy.__version__,
            "platform": platform.platform()}


def spec_of(row: dict):
    return row.get("spec_sha256") or (row.get("payload") or {}).get("spec_sha256")


def named(rows: list[dict], name: str, event_type: str | None = "research_decision") -> list[dict]:
    """Rows with this name (and event type; None = any type)."""
    return [r for r in rows if r.get("name") == name and (event_type is None or r.get("event_type") == event_type)]


def frozen_spec(spec: Path, sha: Path) -> tuple[str, dict]:
    if not spec.exists() or not sha.exists():
        raise SystemExit("refused: the spec is not frozen")
    digest = sha_file(spec)
    if digest != sha.read_text().split()[0]:
        raise SystemExit("refused: spec hash differs from the recorded sha256")
    return digest, json.loads(spec.read_text())


def require_registrations(rows: list[dict], digest: str) -> None:
    """The owner approval, the T1 registration and the acquisition registration, each with this spec hash."""
    if not [r for r in named(rows, APPROVAL) if spec_of(r) == digest]:
        raise SystemExit(f"refused: no {APPROVAL} with this spec hash")
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if not regs or any(r.get("spec_sha256") != digest for r in regs):
        raise SystemExit(f"refused: {TRIAL} is not registered with this spec hash")
    if not [r for r in named(rows, ACQ, "dataset_acquisition_registration") if spec_of(r) == digest]:
        raise SystemExit(f"refused: {ACQ} is not registered with this spec hash")


def receipt_manifest(rows: list[dict], digest: str) -> str:
    """The MANIFEST.json sha256 pinned by the acquisition receipts for this spec: exactly one distinct value."""
    receipts = [r for r in rows if r.get("event_type") == "dataset_acquisition_receipt"
                and (r.get("payload") or {}).get("acquisition") == ACQ and spec_of(r) == digest]
    if not receipts:
        raise SystemExit(f"refused: no dataset_acquisition_receipt for {ACQ} with this spec hash")
    manifests = {(r.get("payload") or {}).get("manifest_sha256") for r in receipts}
    if None in manifests:
        raise SystemExit("refused: a dataset_acquisition_receipt carries no manifest_sha256")
    if len(manifests) != 1:
        raise SystemExit(f"refused: {len(manifests)} different receipt manifests; expected one")
    return manifests.pop()


def verify_manifest(root: Path, raw: Path, manifest: Path, expected_sha: str, digest: str) -> list[Path]:
    """Every raw file hashed against the manifest that the receipt pins, with no unlisted file. Parses no data file
    and prints nothing from the data; returns the verified file list."""
    if not manifest.exists():
        raise SystemExit("refused: MANIFEST.json is missing")
    if sha_file(manifest) != expected_sha:
        raise SystemExit("refused: MANIFEST.json differs from the acquisition receipt")
    document = json.loads(manifest.read_text())
    if document.get("spec_sha256") != digest:
        raise SystemExit("refused: the manifest was written for another spec hash")
    listed = document.get("sha256") or {}
    on_disk = {p.relative_to(root).as_posix() for p in raw.rglob("*.json.gz")}
    if set(listed) != on_disk:
        raise SystemExit(f"refused: raw files differ from the manifest ({len(on_disk - set(listed))} unlisted, "
                         f"{len(set(listed) - on_disk)} missing)")
    bad = sum(1 for rel, h in listed.items() if sha_file(root / rel) != h)
    if bad:
        raise SystemExit(f"refused: {bad} raw files differ from their manifest hash")
    return [root / rel for rel in sorted(listed)]


def matching_admission(rows: list[dict], digest: str, manifest_sha: str, *code_maps: dict) -> dict | None:
    """The ADMISSION-PASSED decision for this spec and receipt manifest whose engine, admission-code and calendar
    hashes equal those in every given code map (the CODE-FREEZE pins, the current files); None if there is none."""
    for r in named(rows, ADMISSION_PASSED):
        p = r.get("payload") or {}
        if r.get("spec_sha256") != digest or p.get("spec_sha256") != digest or p.get("manifest_sha256") != manifest_sha:
            continue
        if all(p.get(key) is not None and p.get(key) == code.get(path)
               for code in code_maps for key, path in ADMISSION_PINS.items()):
            return r
    return None
