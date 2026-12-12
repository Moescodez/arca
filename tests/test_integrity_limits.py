"""Overwritten, unrecoverable research files carry an INTEGRITY_LIMITED label wherever they are read."""
from __future__ import annotations

import hashlib
import json

from src.research import integrity_limits as il
from src.research.experiment_registry import read_registry

MANIFEST = json.loads(il.MANIFEST.read_text())


def test_the_four_files_are_listed_unchanged_and_without_replacement():
    assert len(MANIFEST["files"]) == 4
    for rel, entry in MANIFEST["files"].items():
        assert entry["status"] == "INTEGRITY_LIMITED" and entry["replacement"].startswith("NONE")
        assert hashlib.sha256((il.ROOT / rel).read_bytes()).hexdigest() == entry["current_sha256"], rel


def test_labels_resolve_for_relative_and_absolute_paths_and_not_for_others():
    rel = "reports/futures/tradingview_m2k_validation/recovery_v1/v3_validation_result_v2.json"
    assert il.integrity_limit(rel)["status"] == "INTEGRITY_LIMITED"
    assert il.integrity_limit(il.ROOT / rel)["file"] == rel
    assert il.integrity_limit("reports/futures/tradingview_m2k_validation/recovery_v1/v3_validation_result.json") is None


def test_operations_status_carries_the_label_and_the_registry_records_each_finding():
    from src.research.futures_operations_status import _validation_status

    status = _validation_status()
    assert status["result_integrity"]["status"] == "INTEGRITY_LIMITED"
    names = {r.get("name") for r in read_registry() if r.get("event_type") == "integrity_limitation"}
    assert {"INTEGRITY-LIMITED-M2K-Q2-PREFLIGHT-1", "INTEGRITY-LIMITED-M2K-V3-RECOMPUTATION-1",
            "INTEGRITY-LIMITED-ORC-BE-COST-RECONCILIATION-1"} <= names
