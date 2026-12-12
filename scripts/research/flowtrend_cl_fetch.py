#!/usr/bin/env python3
"""Databento bars for FLOWTREND-CL-v1 (Sleeve B): the discovery half only.

    .venv/bin/python scripts/research/flowtrend_cl_fetch.py cost    # free metadata (get_cost, get_record_count)
    .venv/bin/python scripts/research/flowtrend_cl_fetch.py fetch   # the purchase; refuses unless everything below holds

GLBX.MDP3 ohlcv-1m, CL.v.0 and CL.v.1 (continuous), 2010-06-06 to 2021-06-30T21:00:00Z (exclusive), in calendar-year
chunks. The validation half 2021-07-01..2026-06-30 is never requested.

`fetch` refuses unless, in this order:
1. the PURCHASE_APPROVAL line below, read from this file, is a plain non-empty string literal holding the owner's
   words approving this purchase (it is None until then; anything that is not a string literal is refused);
2. the frozen spec and every pinned file match (this file is pinned with the PURCHASE_APPROVAL line normalised);
3. the registry holds the FLOWTREND-CL-v1 registration with the spec's hash and the acquisition row
   DATA-DATABENTO-CL-FLOWTREND-DISC-v1;
4. the window passes src/data_acquisition/protected.py and ends at the frozen end time;
5. a fresh quote, taken first, is at or below $26.50.
A chunk answered with anything but HTTP 200, or with an `x-warning` header, is refused and nothing of it is kept.
The key is read from .env and never printed.

Licence reading (reports/research/green_team_2026-12-08/DATABENTO_LICENCE_CHECK.md, databento.com pages read
2026-12-08): personal internal research with no redistribution is permitted on a reasonable reading of the User
Agreement (1.1, 1.5(e)); use ends at termination (9.3). The question to Databento about later trading a funded account
on this research is unsent. Raw files stay under data/ (gitignored), private, never uploaded.
"""
from __future__ import annotations

import ast
import hashlib
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from src.data_acquisition import protected  # noqa: E402
from src.research import flowtrend_cl as ft  # noqa: E402

# The owner's words approving this purchase, on this ONE line. None means not approved: `fetch` refuses.
PURCHASE_APPROVAL = None

BASE = "https://hist.databento.com/v0"
DATASET, SCHEMA, SYMBOLS, STYPE = "GLBX.MDP3", "ohlcv-1m", "CL.v.0,CL.v.1", "continuous"
LIMIT_USD = 26.50
SOURCE = "scripts/research/flowtrend_cl_fetch.py"
EVIDENCE = ROOT / "reports/research/flowtrend_cl/databento_cost.json"
CHUNKS = ([(ft.DATA_START, "2011-01-01")] + [(f"{y}-01-01", f"{y + 1}-01-01") for y in range(2011, 2021)]
          + [("2021-01-01", ft.DATA_END_EXCLUSIVE)])


def key() -> str:
    from dotenv import dotenv_values
    k = dotenv_values(ROOT / ".env").get("DATABENTO_API_KEY")
    if not k:
        raise SystemExit("DATABENTO_API_KEY is not in .env")
    return k


def metadata(k: str, endpoint: str, start: str, end: str) -> float:
    for attempt in range(6):
        try:
            r = requests.get(f"{BASE}/metadata.{endpoint}", auth=(k, ""), timeout=120,
                             params={"dataset": DATASET, "symbols": SYMBOLS, "schema": SCHEMA, "start": start, "end": end,
                                     "stype_in": STYPE})
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return float(r.json())
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        raise SystemExit(f"{endpoint} failed: HTTP {r.status_code} {r.text[:200]}")
    raise SystemExit(f"{endpoint}: repeated failures")


def quote(k: str) -> dict:
    rows = [{"start": s, "end": e, "usd": metadata(k, "get_cost", s, e), "records": int(metadata(k, "get_record_count", s, e))}
            for s, e in CHUNKS]
    return {"queried_at": datetime.now(timezone.utc).isoformat(), "endpoints": ["metadata.get_cost", "metadata.get_record_count"],
            "dataset": DATASET, "schema": SCHEMA, "symbols": SYMBOLS, "stype_in": STYPE, "rows": rows,
            "total_usd": round(sum(r["usd"] for r in rows), 4), "total_records": sum(r["records"] for r in rows),
            "limit_usd": LIMIT_USD}


def cost() -> int:
    record = quote(key())
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps({k: record[k] for k in ("total_usd", "total_records", "limit_usd")}))
    return 0 if record["total_usd"] <= LIMIT_USD else 3


def check_window() -> None:
    if CHUNKS[0][0] != ft.DATA_START or CHUNKS[-1][1] != ft.DATA_END_EXCLUSIVE:
        raise SystemExit("refused: the chunks do not match the frozen window")
    if any(a[1] != b[0] for a, b in zip(CHUNKS[:-1], CHUNKS[1:])):
        raise SystemExit("refused: the chunks are not contiguous")
    protected.assert_permitted("CL", date.fromisoformat(CHUNKS[0][0]), date.fromisoformat(CHUNKS[-1][1][:10]))


def file_name(start: str, end: str) -> str:
    return f"{SCHEMA}_{start}_{end.replace(':', '')}.csv"


def read_approval(path: Path | None = None) -> str:
    """The owner's approval, parsed from this file's own PURCHASE_APPROVAL line. That line is the only one the hash pin
    does not cover, so it must be a plain string literal: anything else (None, an expression, a second statement) is
    refused."""
    lines = [line for line in Path(path or __file__).read_text().split("\n") if line.startswith(ft.APPROVAL_LINE)]
    if len(lines) != 1:
        raise SystemExit(f"refused: expected exactly one line starting with {ft.APPROVAL_LINE!r}")
    try:
        value = ast.literal_eval(lines[0][len(ft.APPROVAL_LINE):].strip())
    except (ValueError, SyntaxError):
        raise SystemExit("refused: the PURCHASE_APPROVAL line is not a plain string literal") from None
    if not (isinstance(value, str) and value.strip()):
        raise SystemExit("refused: the purchase is not approved (PURCHASE_APPROVAL is not a non-empty string)")
    return value


def download_chunk(k: str, start: str, end: str, target: Path) -> dict:
    """One chunk to `target`. Only a complete, unwarned answer is kept: HTTP 206 (partial) or any `x-warning` header
    is refused before a byte is written."""
    resp = requests.post(f"{BASE}/timeseries.get_range", auth=(k, ""), timeout=900, stream=True,
                         data={"dataset": DATASET, "symbols": SYMBOLS, "schema": SCHEMA, "start": start, "end": end,
                               "stype_in": STYPE, "encoding": "csv", "compression": "none", "pretty_px": "true",
                               "pretty_ts": "true", "map_symbols": "true"})
    warning = resp.headers.get("x-warning")
    if resp.status_code != 200 or warning:
        raise SystemExit(f"refused: {start}: HTTP {resp.status_code}" + (f", x-warning: {str(warning)[:200]}" if warning else "")
                         + "; nothing was kept from this chunk")
    h = hashlib.sha256()
    tmp = target.with_suffix(".part")
    with tmp.open("wb") as fh:
        for chunk in resp.iter_content(1 << 20):
            fh.write(chunk)
            h.update(chunk)
    tmp.rename(target)
    return {"bytes": target.stat().st_size, "sha256": h.hexdigest(), "http_status": resp.status_code}


def fetch(rows: list[dict] | None = None) -> int:
    approval = read_approval()
    _, digest = ft.verify_pins(ROOT)
    if rows is None:
        from src.research.experiment_registry import read_registry
        rows = read_registry()
    ft.require_registration(rows, digest)
    acquisition = ft.named_rows(rows, "dataset_acquisition_registration", ft.ACQUISITION)
    if len(acquisition) != 1 or acquisition[0]["payload"].get("spec_sha256") != digest:
        raise SystemExit(f"refused: the acquisition row {ft.ACQUISITION} is not in the registry for this spec")
    check_window()
    k = key()
    fresh = quote(k)
    if fresh["total_usd"] > LIMIT_USD:
        raise SystemExit(f"refused: the fresh quote ${fresh['total_usd']:.2f} is above the limit ${LIMIT_USD:.2f}")
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(fresh, indent=1) + "\n")
    from src.backtest.gold import registry_events as events
    folder = ROOT / ft.RAW_REL
    folder.mkdir(parents=True, exist_ok=True)
    for (start, end), quoted in zip(CHUNKS, fresh["rows"]):
        target = folder / file_name(start, end)
        if target.exists():
            print(f"  exists: {target.name}")
            continue
        got = download_chunk(k, start, end, target)
        events.record("dataset_acquisition_receipt", f"{ft.ACQUISITION}-{start}",
                      {"instrument": "CL", "acquisition": ft.ACQUISITION, "acquisition_event_id": acquisition[0]["event_id"],
                       "for": ft.ID, "file": target.name, "schema": SCHEMA, "symbols": SYMBOLS, "stype_in": STYPE,
                       "start": start, "end": end, **got, "quoted_usd": quoted["usd"], "quoted_records": quoted["records"],
                       "approval": approval, "x_warning": None, "fetched_at": datetime.now(timezone.utc).isoformat()},
                      source=SOURCE)
        print(f"  {start}..{end}: {got['bytes']:,} bytes, HTTP {got['http_status']}", flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["cost"]:
        raise SystemExit(cost())
    if sys.argv[1:] == ["fetch"]:
        raise SystemExit(fetch())
    raise SystemExit("usage: cost | fetch")
