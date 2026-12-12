#!/usr/bin/env python3
"""Databento bars for FLOWTREND-CL-v2 (Sleeve B): completes the discovery-half purchase that v1 could not.

    .venv/bin/python scripts/research/flowtrend_cl_v2_fetch.py cost    # free metadata (get_cost, get_record_count)
    .venv/bin/python scripts/research/flowtrend_cl_v2_fetch.py fetch   # the purchase; refuses unless everything below holds

Same dataset, symbols, window, chunks and raw folder as v1 (scripts/research/flowtrend_cl_fetch.py, whose key, quote,
window check, chunk list and approval parser are reused unchanged). The validation half is never requested.

`fetch` refuses unless, in this order:
1. the PURCHASE_APPROVAL line below, read from this file, is a plain non-empty string literal holding the owner's
   words approving the v2 purchase (None until then);
2. the frozen v2 spec and every pinned file match (both fetch scripts are pinned with that line normalised);
3. the registry holds the FLOWTREND-CL-v2 registration with the spec's hash and the acquisition row
   DATA-DATABENTO-CL-FLOWTREND-DISC-v2;
4. the window passes src/data_acquisition/protected.py and the chunks are the frozen ones;
5. each of the four chunks v1 received has its v1 receipt in the registry equal to the frozen facts, and the file on
   disk has that receipt's size and sha256 (the file is hashed here, once; it is not parsed and not re-downloaded);
6. no chunk still to buy has a file without a v2 receipt, or a v2 receipt without its file;
7. a fresh quote, taken first, is at or below $26.50 for the full window AND at or below $18.77 for the eight
   chunks still to buy.
Nothing is written to the registry before all seven hold. Then the four delivered chunks get a v2 receipt each
(adopted_from DATA-DATABENTO-CL-FLOWTREND-DISC-v1, no network call), and the other eight are downloaded.

A downloaded chunk is kept only on HTTP 200 with no `x-warning`, or with warnings that are all the vendor's
reduced-quality-days warning, naming only frozen degraded dates, on a chunk whose range holds a frozen degraded day
(src/research/flowtrend_cl_v2.warning_refusal). Anything else is refused and nothing of that chunk is kept. The
receipt records the full warning text. The key is read from .env and never printed.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from src.research import flowtrend_cl_v2 as ft  # noqa: E402

# The owner's words approving the v2 purchase, on this ONE line. None means not approved: `fetch` refuses.
PURCHASE_APPROVAL = None

base = ft.v1_script(ROOT, "flowtrend_cl_fetch", "_flowtrend_cl_v2_fetch_base")
SOURCE = "scripts/research/flowtrend_cl_v2_fetch.py"
EVIDENCE = ROOT / "reports/research/flowtrend_cl/databento_cost_v2.json"


def read_approval() -> str:
    return base.read_approval(Path(__file__))


def remaining_usd(fresh: dict) -> float:
    return round(sum(r["usd"] for r in fresh["rows"] if r["start"] not in ft.ADOPTED), 4)


def cost() -> int:
    fresh = base.quote(base.key())
    fresh.update(limit_usd=ft.LIMITS["full_window_usd"], remaining_usd=remaining_usd(fresh),
                 limit_remaining_usd=ft.LIMITS["remaining_usd"])
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(fresh, indent=1) + "\n")
    print(json.dumps({k: fresh[k] for k in ("total_usd", "limit_usd", "remaining_usd", "limit_remaining_usd", "total_records")}))
    return 0 if fresh["total_usd"] <= fresh["limit_usd"] and fresh["remaining_usd"] <= fresh["limit_remaining_usd"] else 3


def check_adoption(rows: list[dict], folder: Path) -> None:
    """The four delivered chunks: the v1 receipt in the registry must equal the frozen facts, and the file on disk
    must have that receipt's size and sha256. No network call."""
    for start, frozen in ft.ADOPTED.items():
        hits = ft.named_rows(rows, "dataset_acquisition_receipt", f"{ft.ADOPTED_FROM}-{start}")
        seen = [{"file": r["payload"].get("file"), "bytes": r["payload"].get("bytes"), "sha256": r["payload"].get("sha256"),
                 "v1_receipt_event_id": r.get("event_id")} for r in hits if r["payload"].get("acquisition") == ft.ADOPTED_FROM]
        if seen != [frozen]:
            raise SystemExit(f"refused: the v1 receipt for the {start} chunk is not in the registry as frozen in the v2 spec")
        path = folder / frozen["file"]
        if not path.exists() or path.stat().st_size != frozen["bytes"] or ft.sha(path) != frozen["sha256"]:
            raise SystemExit(f"refused: {frozen['file']} differs from its v1 receipt; the chunk is not adopted")


def download_chunk(k: str, start: str, end: str, target: Path) -> dict:
    """One chunk to `target`, kept only when ft.warning_refusal allows the answer. A refusal writes no byte."""
    resp = requests.post(f"{base.BASE}/timeseries.get_range", auth=(k, ""), timeout=900, stream=True,
                         data={"dataset": base.DATASET, "symbols": base.SYMBOLS, "schema": base.SCHEMA, "start": start,
                               "end": end, "stype_in": base.STYPE, "encoding": "csv", "compression": "none",
                               "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"})
    warning = resp.headers.get("x-warning")
    refusal = ft.warning_refusal(resp.status_code, warning, start, end)
    if refusal:
        resp.close()
        raise SystemExit(f"refused: {start}: {refusal}" + (f"; x-warning: {warning}" if warning is not None else "")
                         + "; nothing was kept from this chunk")
    h = hashlib.sha256()
    tmp = target.with_suffix(".part")
    with tmp.open("wb") as fh:
        for chunk in resp.iter_content(1 << 20):
            fh.write(chunk)
            h.update(chunk)
    tmp.rename(target)
    return {"bytes": target.stat().st_size, "sha256": h.hexdigest(), "http_status": resp.status_code, "x_warning": warning}


def fetch(rows: list[dict] | None = None, folder: Path | None = None, record=None) -> int:
    approval = read_approval()
    spec, digest = ft.verify_pins(ROOT)
    if rows is None:
        from src.research.experiment_registry import read_registry
        rows = read_registry()
    ft.require_registration(rows, digest)
    acquisition = ft.named_rows(rows, "dataset_acquisition_registration", ft.ACQUISITION)
    if len(acquisition) != 1 or acquisition[0]["payload"].get("spec_sha256") != digest:
        raise SystemExit(f"refused: the acquisition row {ft.ACQUISITION} is not in the registry for this spec")
    base.check_window()
    if [base.file_name(s, e) for s, e in base.CHUNKS] != spec["data"]["chunk_files"]:
        raise SystemExit("refused: the chunks do not match the frozen chunk files")
    folder = folder or ROOT / ft.RAW_REL
    check_adoption(rows, folder)
    done = ft.receipts(rows)
    for start, end in base.CHUNKS:
        name = base.file_name(start, end)
        if (name in done) != (folder / name).exists() and start not in ft.ADOPTED:
            raise SystemExit(f"refused: {name} and its v2 receipt do not both exist; resolve that before fetching")
    k = base.key()
    fresh = base.quote(k)
    fresh.update(limit_usd=ft.LIMITS["full_window_usd"], remaining_usd=remaining_usd(fresh),
                 limit_remaining_usd=ft.LIMITS["remaining_usd"])
    if fresh["total_usd"] > fresh["limit_usd"]:
        raise SystemExit(f"refused: the fresh full-window quote ${fresh['total_usd']:.2f} is above the limit ${fresh['limit_usd']:.2f}")
    if fresh["remaining_usd"] > fresh["limit_remaining_usd"]:
        raise SystemExit(f"refused: the fresh quote for the eight remaining chunks ${fresh['remaining_usd']:.2f} is above "
                         f"the limit ${fresh['limit_remaining_usd']:.2f}")
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(fresh, indent=1) + "\n")
    if record is None:
        from src.backtest.gold import registry_events as events
        record = events.record
    common = {"instrument": "CL", "acquisition": ft.ACQUISITION, "acquisition_event_id": acquisition[0]["event_id"],
              "for": ft.ID, "schema": base.SCHEMA, "symbols": base.SYMBOLS, "stype_in": base.STYPE, "approval": approval}
    for (start, end), quoted in zip(base.CHUNKS, fresh["rows"]):
        name = base.file_name(start, end)
        if name in done:
            print(f"  receipted: {name}")
            continue
        now = datetime.now(timezone.utc).isoformat()
        if start in ft.ADOPTED:
            frozen = ft.ADOPTED[start]
            payload = {**common, "file": name, "start": start, "end": end, "bytes": frozen["bytes"], "sha256": frozen["sha256"],
                       "adopted_from": ft.ADOPTED_FROM, "adopted_receipt_event_id": frozen["v1_receipt_event_id"],
                       "downloaded": False, "adopted_at": now,
                       "note": "Adopted by hash: the file on disk matched the v1 receipt. No request was sent."}
        else:
            got = download_chunk(k, start, end, folder / name)
            payload = {**common, "file": name, "start": start, "end": end, **got, "downloaded": True,
                       "frozen_degraded_days_in_chunk": ft.degraded_days_in(start, end), "quoted_usd": quoted["usd"],
                       "quoted_records": quoted["records"], "fetched_at": now}
        record("dataset_acquisition_receipt", f"{ft.ACQUISITION}-{start}", payload, source=SOURCE)
        print(f"  {start}..{end}: {payload['bytes']:,} bytes, " + ("downloaded" if payload["downloaded"] else "adopted"), flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["cost"]:
        raise SystemExit(cost())
    if sys.argv[1:] == ["fetch"]:
        raise SystemExit(fetch())
    raise SystemExit("usage: cost | fetch")
