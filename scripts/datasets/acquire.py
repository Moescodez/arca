#!/usr/bin/env python3
"""Historical data acquisition front end (src/data_acquisition). Opens no strategy and runs no backtest.

    .venv/bin/python scripts/datasets/acquire.py sources
    .venv/bin/python scripts/datasets/acquire.py plan  cftc_cot COT-GC 1986-01-01 2026-06-30        # dry run
    .venv/bin/python scripts/datasets/acquire.py fetch cftc_cot COT-GC 2024-01-01 2026-06-30 [--max-mb 50]
    .venv/bin/python scripts/datasets/acquire.py catalog [--search gold]

`fetch` first records, once per adapter version and instrument, a `dataset_acquisition_registration` in the
research registry (append-only, through its checksum chain). After each run it records a
`dataset_acquisition_receipt` with every new file's sha256. Re-running resumes: receipted files are skipped.
Every refusal (terms, protected window, disk, budget, corruption) happens before the affected request.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import catalog, core  # noqa: E402
from src.data_acquisition.adapters.cftc import CftcCot  # noqa: E402
from src.data_acquisition.adapters.treasury import TreasuryYieldCurve  # noqa: E402
from src.data_acquisition.adapters.massive_fx import MassiveFxGold  # noqa: E402

ADAPTERS = {"cftc_cot": CftcCot, "us_treasury": TreasuryYieldCurve, "massive_fx": MassiveFxGold}


def registry_name(adapter, instrument: str) -> str:
    return f"DATA-{adapter.NAME.upper()}-{instrument}-ACQUISITION-v{adapter.VERSION}"


def register(adapter, instrument: str) -> None:
    from dataclasses import asdict
    from src.backtest.gold.registry_events import record
    record("dataset_acquisition_registration", registry_name(adapter, instrument), {
        "instrument": instrument, "adapter": adapter.NAME, "adapter_version": adapter.VERSION,
        "terms": asdict(adapter.TERMS), "role": "EXPLORATORY_CONTEXT",
        "rule": "raw files immutable after receipt; protected windows refused (src/data_acquisition/protected.py); "
                "no strategy run on this data without its own registered study"},
        source=f"src/data_acquisition/adapters/{adapter.NAME}")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sources")
    for name in ("plan", "fetch"):
        s = sub.add_parser(name)
        s.add_argument("adapter", choices=sorted(ADAPTERS))
        s.add_argument("instrument")
        s.add_argument("start", type=date.fromisoformat)
        s.add_argument("end", type=date.fromisoformat)
        s.add_argument("--max-mb", type=float, default=core.MAX_BYTES / 1e6)
    c = sub.add_parser("catalog")
    c.add_argument("--search")
    a = p.parse_args()
    if a.cmd == "sources":
        for name, cls in ADAPTERS.items():
            t = cls.TERMS
            print(json.dumps({"adapter": name, "status": t.status, "checked": t.checked, "provider": t.provider,
                              "summary": t.summary, "sources": t.sources}, indent=1))
        return 0
    if a.cmd == "catalog":
        cat = catalog.build()
        path = catalog.write(cat)
        rows = catalog.search(cat, a.search) if a.search else cat["entries"]
        for e in rows:
            print(f"{e['id'][:46]:46} {str(e.get('instrument'))[:24]:24} {str(e.get('start') or '')[:10]:10} "
                  f"{str(e.get('end') or '')[:10]:10} {e.get('role')}")
        print(f"{len(rows)} entries; written {path.relative_to(ROOT)}")
        return 0
    adapter = ADAPTERS[a.adapter]()
    try:
        if a.cmd == "plan":
            print(json.dumps(core.acquire(adapter, a.instrument, a.start, a.end, dry_run=True,
                                          max_bytes=int(a.max_mb * 1e6)), indent=1, default=str))
            return 0
        core.acquire(adapter, a.instrument, a.start, a.end, dry_run=True, max_bytes=int(a.max_mb * 1e6))  # gates first
        register(adapter, a.instrument)
        out = core.acquire(adapter, a.instrument, a.start, a.end, max_bytes=int(a.max_mb * 1e6),
                           progress=lambda line: print(datetime.now(timezone.utc).strftime("%H:%M:%S"), line, flush=True))
    except core.Refused as exc:
        print(json.dumps({"refused": str(exc)}, indent=1))
        return 2
    # Every receipted file must reach the registry, including those from a run that was interrupted before its own
    # receipt event: reconcile against what the registry already records for this acquisition.
    from src.backtest.gold.registry_events import record
    from src.research.experiment_registry import read_registry
    folder = core.folder(adapter, a.instrument)
    prefix = f"{registry_name(adapter, a.instrument)}-RECEIPT-"
    stem = lambda path: path.rsplit(".", 1)[0] if path.endswith((".csv", ".xml", ".json", ".bin")) else path
    recorded = {stem(path) for r in read_registry() if r.get("event_type") == "dataset_acquisition_receipt"
                and r.get("name", "").startswith(prefix) for path in r["payload"].get("files", {})}  # early receipts lack suffixes
    files = {}
    for rec_path in sorted((folder / "raw").glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        raw = next(p for p in (folder / "raw").glob(f"{rec['key']}.*") if not p.name.endswith(".receipt.json"))
        if stem(str(raw.relative_to(ROOT))) not in recorded:
            files[str(raw.relative_to(ROOT))] = rec["sha256"]
    if files:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        record("dataset_acquisition_receipt", f"{registry_name(adapter, a.instrument)}-RECEIPT-{stamp}",
               {"instrument": a.instrument, "adapter": adapter.NAME, "start": str(a.start), "end": str(a.end),
                "fetched_bytes": out["fetched_bytes"], "files": files,
                "reconciled_from_earlier_runs": len(files) - len(out["fetched"])},
               source=f"src/data_acquisition/adapters/{adapter.NAME}")
    print(json.dumps({k: out[k] for k in ("adapter", "instrument", "chunks", "already_done", "pending", "fetched_bytes")}
                     | {"fetched": len(out["fetched"])}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
