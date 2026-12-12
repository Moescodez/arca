#!/usr/bin/env python3
"""Manifest and independent verification for the private encrypted backup of the Databento gold history:
data/futures/gold_gc_hist_v1 and data/futures/gold_mgc_hist_v1 (owner: "Yes, add a backup", 2026-11-10).

    .venv/bin/python scripts/gold/databento_private_backup.py manifest        # BACKUP_MANIFEST.json into each data folder
    .venv/bin/python scripts/gold/databento_private_backup.py verify MOUNT     # compare a mounted copy of the image

The manifest hashes every file and records registry provenance (acquisition, receipts, admissions, the 2026-11-10
redesignation) and the licence conditions. Verification re-hashes the copy and the originals, and checks every raw
file against its acquisition receipt in the registry. Neither step reads prices. The image itself is created and
encrypted from the owner's terminal with a passphrase only the owner holds (as gold_mgc_v1_private).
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

MANIFEST = "BACKUP_MANIFEST.json"
REUSE = "GOLD-DATABENTO-HIST-2018-2024-REDESIGNATION-1"
SETS = {
    "gold_gc_hist_v1": {"acquisition": "GOLD-GC-HIST-ACQUISITION-v1", "admissions": ["GOLD-GC-HIST-ADMISSION-v1-history"]},
    "gold_mgc_hist_v1": {"acquisition": "GOLD-MGC-HIST-ACQUISITION-v1",
                         "admissions": ["GOLD-MGC-HIST-ADMISSION-v2-history", "GOLD-MGC-HIST-ADMISSION-v2-reconciliation"]},
}
TERMS = {
    "source": "Databento GLBX.MDP3 (CME Globex), ohlcv-1m and definition",
    "terms_read": "Databento User Agreement effective 2024-01-31, read 2026-11-05 (GOLD-MGC-HIST-PARTITION-PLAN-v1)",
    "basis": "Section 1.1: non-exclusive licence solely for internal purposes while the account is in good standing. A private "
             "copy on the same Mac, encrypted, for loss protection only",
    "restrictions": ["Internal research only; no redistribution, sharing or publication",
                     "Not to Git, iCloud, public cloud or another device",
                     "Section 9.3: on termination, use ends; delete this copy together with the originals",
                     "Use is governed by GOLD-DATABENTO-HIST-2018-2024-REDESIGNATION-1 (development for unrelated hypotheses, with disclosure)"],
    "contents": "GC and MGC front-contract history 2018-07-02..2024-10-31 and the MGC reconciliation window 2025-03-17..2025-04-30. "
                "No 2026 data, no holdout, nothing from GC 2010-2018",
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


def receipts(acquisition: str) -> list[dict]:
    from src.research.experiment_registry import read_registry
    return [r for r in read_registry() if r.get("event_type") == "dataset_acquisition_receipt" and r.get("name", "").startswith(acquisition + "-")]


def manifest() -> int:
    reuse = events.require("research_decision", REUSE)
    out = {}
    for name, meta in SETS.items():
        base = ROOT / "data/futures" / name
        acq = events.require("dataset_acquisition_registration", meta["acquisition"])
        recs = receipts(meta["acquisition"])
        adm = [events.require("dataset_admission", a) for a in meta["admissions"]]
        files = inventory(base)
        body = {"folder": f"data/futures/{name}", "created_at": datetime.now(timezone.utc).isoformat(), "files": files,
                "file_count": len(files), "bytes": sum(f["bytes"] for f in files.values()),
                "provenance": {"acquisition_event": acq["event_checksum"],
                               "receipts": {r["name"]: {"event": r["event_checksum"], "sha256": r["payload"]["sha256"]} for r in recs},
                               "admission_events": {a["name"]: a["event_checksum"] for a in adm}, "redesignation_event": reuse["event_checksum"],
                               "registry": "data/research/experiment_registry.jsonl"},
                "licence": TERMS}
        body["manifest_sha256"] = events.digest({k: v for k, v in body.items() if k != "created_at"})
        (base / MANIFEST).write_text(json.dumps(body, indent=2) + "\n")
        out[name] = {"files": body["file_count"], "bytes": body["bytes"], "receipts": len(recs), "manifest_sha256": body["manifest_sha256"]}
    print(json.dumps(out, indent=1))
    return 0


def verify(mount: Path) -> int:
    report, failures = {}, []
    for name, meta in SETS.items():
        base, copy = ROOT / "data/futures" / name, mount / name
        if not (copy / MANIFEST).exists():
            failures.append(f"{name}: no manifest in the copy")
            continue
        m, original = json.loads((copy / MANIFEST).read_text()), json.loads((base / MANIFEST).read_text())
        if m != original:
            failures.append(f"{name}: manifest in copy differs from the original")
        got = inventory(copy)
        for rel, fm in m["files"].items():
            if rel not in got:
                failures.append(f"{name}: missing {rel}")
            elif got[rel] != fm:
                failures.append(f"{name}: hash or size differs {rel}")
            elif sha(base / rel) != fm["sha256"]:
                failures.append(f"{name}: original changed {rel}")
        failures += [f"{name}: unexpected {r}" for r in set(got) - set(m["files"])]
        copy_hashes = {v["sha256"] for k, v in got.items() if k.startswith("raw/")}
        recs = receipts(meta["acquisition"])
        missing = [r["name"] for r in recs if r["payload"]["sha256"] not in copy_hashes]
        failures += [f"{name}: raw file for receipt {n} not found by hash" for n in missing]
        report[name] = {"files_checked": len(m["files"]), "receipts_checked": len(recs), "receipts_matched": len(recs) - len(missing),
                        "raw_files_without_receipt": sorted(k for k, v in got.items() if k.startswith("raw/")
                                                            and v["sha256"] not in {r["payload"]["sha256"] for r in recs})}
    print(json.dumps({"verified": not failures, "sets": report, "failures": failures[:20]}, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["manifest"]:
        raise SystemExit(manifest())
    if sys.argv[1:2] == ["verify"] and len(sys.argv) == 3:
        raise SystemExit(verify(Path(sys.argv[2])))
    raise SystemExit(__doc__)
