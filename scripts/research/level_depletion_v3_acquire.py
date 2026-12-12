#!/usr/bin/env python3
"""LEVEL-DEPLETION v3: acquire NQ 2010-06-06..2018-12-31 (Databento GLBX.MDP3, ohlcv-1m + definition).

Owner approval 2026-11-18: "I support proceeding with the historical NQ data acquisition, with a maximum budget of $12.50,
subject to verifying the Databento licensing terms and the exact final quote." Licence read the same day:
docs/research/level_depletion/v3/LICENCE_CHECK.md (User Agreement effective 2024-01-31: §1.1 internal business use while the
account is in good standing; §1.5(e) no Redistribution; §9.3 use ends on termination).

1. Re-quotes the exact symbol set (the roll candidates in v3/NQ_QUOTE_VERIFIED.json) and REFUSES above $12.50.
2. Downloads per calendar year, same CSV format as data/futures/c1_hist_b_v1/raw, into data/futures/nq_hist_2010_2018_v1/raw.
3. Writes local receipts (sha256, bytes, HTTP status) to reports/research/nq_hist_2010_2018_v1/ACQUISITION.json.
   No registry write: the acquisition event is proposed for owner approval separately.
The key is read from .env and never printed. Bars are private and never uploaded.

    .venv/bin/python scripts/research/level_depletion_v3_acquire.py quote
    .venv/bin/python scripts/research/level_depletion_v3_acquire.py fetch
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/research"))
import requests  # noqa: E402
from c1_hist_databento import BASE, DATASET, get_cost, key  # noqa: E402
sys.path.insert(0, str(ROOT))
from datetime import date, timedelta  # noqa: E402
from src.data_acquisition import protected  # noqa: E402

LIMIT_USD = 12.50
SCHEMAS = ("ohlcv-1m", "definition")
PLAN = ROOT / "docs/research/level_depletion/v3/NQ_QUOTE_VERIFIED.json"
FOLDER = ROOT / "data/futures/nq_hist_2010_2018_v1/raw"
EVID = ROOT / "reports/research/nq_hist_2010_2018_v1"


def chunks():
    rows = json.loads(PLAN.read_text())["rows"]
    seen = {}
    for r in rows:
        seen.setdefault((r["start"], r["end"]), r["symbols"])
    return [(s, e, syms) for (s, e), syms in sorted(seen.items())]


def quote(k) -> dict:
    rows = [{"start": s, "end": e, "symbols": syms, "schema": sc, "usd": round(get_cost(k, syms, sc, s, e), 6)}
            for s, e, syms in chunks() for sc in SCHEMAS]
    return {"queried_at": datetime.now(timezone.utc).isoformat(), "rows": rows, "total_usd": round(sum(r["usd"] for r in rows), 4)}


def main(cmd: str) -> int:
    k = key()
    q = quote(k)
    print(f"final quote ${q['total_usd']:.4f} (limit ${LIMIT_USD:.2f})")
    if cmd == "quote":
        return 0
    if q["total_usd"] > LIMIT_USD:
        raise SystemExit("refused: final quote above the approved $12.50; nothing fetched")
    FOLDER.mkdir(parents=True, exist_ok=True)
    EVID.mkdir(parents=True, exist_ok=True)
    receipts = []
    for start, end, symbols in chunks():
        # refused before any byte is fetched if a chunk touches a protected window (end is exclusive)
        protected.assert_permitted("NQ", date.fromisoformat(start), date.fromisoformat(end) - timedelta(days=1))
        for schema in SCHEMAS:
            target = FOLDER / f"{schema}_{start}_{end}.csv"
            if target.exists():
                receipts.append({"schema": schema, "start": start, "end": end, "file": target.name, "status": "exists",
                                 "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "bytes": target.stat().st_size})
                continue
            resp = requests.post(f"{BASE}/timeseries.get_range", auth=(k, ""), timeout=900, stream=True,
                                 data={"dataset": DATASET, "symbols": ",".join(symbols), "schema": schema, "start": start,
                                       "end": end, "stype_in": "raw_symbol", "encoding": "csv", "pretty_px": "true",
                                       "pretty_ts": "true", "map_symbols": "true"})
            if resp.status_code not in (200, 206):
                raise SystemExit(f"{schema} {start}: HTTP {resp.status_code} {resp.text[:200]}")
            h = hashlib.sha256()
            tmp = target.with_suffix(".part")
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(1 << 20):
                    fh.write(chunk)
                    h.update(chunk)
            tmp.rename(target)
            receipts.append({"schema": schema, "start": start, "end": end, "symbols": symbols, "file": target.name,
                             "bytes": target.stat().st_size, "sha256": h.hexdigest(), "http_status": resp.status_code,
                             "x_warning": resp.headers.get("x-warning"), "fetched_at": datetime.now(timezone.utc).isoformat()})
            print(f"  {schema} {start}..{end}: {target.stat().st_size:,} bytes, HTTP {resp.status_code}", flush=True)
    (EVID / "ACQUISITION.json").write_text(json.dumps(
        {"dataset": DATASET, "schemas": list(SCHEMAS), "final_quote": q, "limit_usd": LIMIT_USD,
         "approval": "Owner 2026-11-18: proceed with NQ 2010-2018 acquisition, maximum $12.50, after licence and final-quote check",
         "licence": "Databento User Agreement (eff. 2024-01-31) §1.1 internal business use while in good standing; §1.5(e) no "
                    "Redistribution; §9.3 use ends on termination. Exchange Data Policy (eff. 2025-04-08): CME data older than 8 hours "
                    "is historical. Private, local, never uploaded.",
         "registry": "not written; acquisition event proposed for owner approval", "receipts": receipts}, indent=1))
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] not in (["quote"], ["fetch"]):
        raise SystemExit("usage: quote | fetch")
    raise SystemExit(main(sys.argv[1]))
