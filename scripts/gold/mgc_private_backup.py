#!/usr/bin/env python3
"""Manifest and independent verification for the private encrypted backup of data/futures/gold_mgc_v1/.

    .venv/bin/python scripts/gold/mgc_private_backup.py manifest          # write BACKUP_MANIFEST.json into the data folder
    .venv/bin/python scripts/gold/mgc_private_backup.py verify /Volumes/gold_mgc_v1   # compare a mounted copy

The manifest hashes every file, records the registry provenance of the acquisition, and states the
licence conditions. Verification re-hashes the copy and the originals and checks raw pages against the
acquisition receipt in the registry. Neither step reads prices.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as events  # noqa: E402

DATA = ROOT / "data/futures/gold_mgc_v1"
MANIFEST = "BACKUP_MANIFEST.json"
ACQ = "GOLD-MGC-ACQUISITION-WARMUP-DEV-v1"
TERMS = {
    "source": "Massive futures REST (CME Group via Massive as Distributor)",
    "terms_read": "massive.com/legal/market-data-terms-of-service, last updated 2026-11-03, read 2026-11-04",
    "basis": "Section 1 licenses personal, non-business use to access, download, store and use. This is a private copy on the same Mac (section 4.3 CME: no more than two devices)",
    "restrictions": ["Personal, non-business, non-commercial research only; no sharing, publication or distribution",
                     "Not to Git, public cloud or another device",
                     "If the licence ends: delete this copy with the originals within 30 days; CME Addendum requires an immediate purge",
                     "Licence for bars that fall outside the plan's history window is not established by the terms; this copy grants no archival right",
                     "Not to be used to train or fine-tune AI models (section 5(g))"],
    "partitions_contained": "warm-up 2024-11-07 to 2024-12-31 and development 2025 only; no validation or holdout bars",
}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def inventory(base: Path) -> dict:
    return {str(p.relative_to(base)): {"bytes": p.stat().st_size, "sha256": sha(p)}
            for p in sorted(base.rglob("*")) if p.is_file() and p.name != MANIFEST and not p.name.startswith(".")}


def manifest() -> int:
    acq = events.require("dataset_acquisition_registration", ACQ)
    rec = events.require("dataset_acquisition_receipt", ACQ + "-RECEIPT")
    adm = [events.require("dataset_admission", n) for n in ("GOLD-MGC-ADMISSION-WARMUP-DEV-v2", "GOLD-MGC-ADMISSION-FULL-SESSION-v3")]
    files = inventory(DATA)
    body = {"folder": "data/futures/gold_mgc_v1", "created_at": datetime.now(timezone.utc).isoformat(), "files": files,
            "file_count": len(files), "bytes": sum(f["bytes"] for f in files.values()),
            "provenance": {"acquisition_event": acq["event_checksum"], "receipt_event": rec["event_checksum"],
                           "admission_events": [a["event_checksum"] for a in adm], "registry": "data/research/experiment_registry.jsonl"},
            "licence": TERMS}
    body["manifest_sha256"] = events.digest({k: v for k, v in body.items() if k != "created_at"})
    (DATA / MANIFEST).write_text(json.dumps(body, indent=2) + "\n")
    print(json.dumps({"files": body["file_count"], "bytes": body["bytes"], "manifest_sha256": body["manifest_sha256"]}))
    return 0


def verify(copy: Path) -> int:
    m = json.loads((copy / MANIFEST).read_text())
    original = json.loads((DATA / MANIFEST).read_text())
    failures = []
    if m != original:
        failures.append("manifest in copy differs from original manifest")
    got = inventory(copy)
    for rel, meta in m["files"].items():
        if rel not in got:
            failures.append("missing " + rel)
        elif got[rel] != meta:
            failures.append("hash or size differs " + rel)
        elif sha(DATA / rel) != meta["sha256"]:
            failures.append("original changed " + rel)
    failures += ["unexpected " + r for r in set(got) - set(m["files"])]
    receipt = events.require("dataset_acquisition_receipt", ACQ + "-RECEIPT")["payload"]
    for r in receipt["receipts"]:
        for name, digest in r["raw_sha256"].items():
            rel = f"raw/{r['ticker']}/{name}"
            if got.get(rel, {}).get("sha256") != digest:
                failures.append("raw page differs from registry receipt " + rel)
    print(json.dumps({"verified": not failures, "files_checked": len(m["files"]), "raw_pages_checked_against_registry":
                      sum(len(r["raw_sha256"]) for r in receipt["receipts"]), "failures": failures[:10]}, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["manifest"]:
        raise SystemExit(manifest())
    if sys.argv[1:2] == ["verify"] and len(sys.argv) == 3:
        raise SystemExit(verify(Path(sys.argv[2])))
    raise SystemExit(__doc__)
