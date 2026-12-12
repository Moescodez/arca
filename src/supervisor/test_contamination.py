"""Test-written supervisor records: preserved as evidence, excluded from operational use.

Before the test write guard (157bbbc), tests appended rows to the live decision log and left approved proposals in the
live proposal store. Those records stay where they are. This module lets readers exclude them:
- the implementation gate refuses any listed proposal, whatever its stored status;
- the operational decision-log reader skips listed rows (matched by the sha256 of the raw line).
The list is ``configs/test_contamination_exclusions.json``. A missing or unreadable list fails closed for proposals.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

EXCLUSIONS_PATH = Path(__file__).resolve().parents[2] / "configs" / "test_contamination_exclusions.json"


@lru_cache(maxsize=1)
def _load(path: str = str(EXCLUSIONS_PATH)) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def excluded_proposal_ids() -> frozenset[str] | None:
    """Upper-cased proposal ids of test-written proposals; None if the list cannot be read."""
    data = _load()
    if data is None:
        return None
    return frozenset(str(p["proposal_id"]).upper() for p in data.get("proposals", []))


def excluded_row_hashes() -> frozenset[str]:
    data = _load() or {}
    return frozenset(r["sha256"] for r in data.get("decision_log_rows", []))


def row_sha256(raw_line: str) -> str:
    return hashlib.sha256(raw_line.encode("utf-8")).hexdigest()
