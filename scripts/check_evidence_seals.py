#!/usr/bin/env python3
"""Read-only check of every sealed evidence folder: re-hash each file listed in a CHECKSUMS.json.

Covers reports/futures/claude_research and reports/futures/trade_first. Skips reports/futures/prospective (it has held
a provider key), never follows an entry outside its own folder, prints paths and verdicts only, and writes nothing.
Exit code 1 if any listed file is missing or changed.

    .venv/bin/python scripts/check_evidence_seals.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPES = ("reports/futures/claude_research", "reports/futures/trade_first")
HEX = set("0123456789abcdef")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    seals = sorted(p for scope in SCOPES for p in (ROOT / scope).rglob("CHECKSUMS.json"))
    bad = files = 0
    for seal in seals:
        folder = seal.parent
        try:
            listed = json.loads(seal.read_text())
        except (OSError, ValueError) as exc:
            print(f"UNREADABLE  {seal.relative_to(ROOT)}: {exc.__class__.__name__}")
            bad += 1
            continue
        if not isinstance(listed, dict):
            print(f"SKIPPED     {seal.relative_to(ROOT)}: not a path-to-sha256 map")
            continue
        problems = []
        for rel, expected in listed.items():
            if not (isinstance(expected, str) and len(expected) == 64 and set(expected) <= HEX):
                continue                                   # metadata entries, not file hashes
            target = (folder / rel).resolve()
            if folder.resolve() not in target.parents:
                problems.append(f"outside folder: {rel}")
                continue
            files += 1
            if not target.is_file():
                problems.append(f"missing: {rel}")
            elif sha(target) != expected:
                problems.append(f"changed: {rel}")
        status = "OK" if not problems else "BROKEN"
        print(f"{status:11s} {folder.relative_to(ROOT)}" + ("" if not problems else "  " + "; ".join(problems[:5])))
        bad += bool(problems)
    print(f"\n{len(seals)} sealed folders, {files} files checked, {bad} with problems")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
