#!/usr/bin/env python3
"""Continue the registered Databento history fetch when the API answers HTTP 206 (data returned with warnings).

databento_mgc.py (hashed into the GOLD-G3-QUIET plan, so not edited) treats any non-200 as failure. Databento returns 206
when a request spans days its dataset-condition list marks degraded, or when a definition request does not start at UTC
midnight. This script reuses databento_mgc's request plan, partition guard and file names unchanged; it accepts 200 and 206,
stores the X-Warning header in each receipt, and saves the dataset-condition list for the history range (metadata only).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import requests  # noqa: E402

import databento_mgc as db  # noqa: E402
from src.backtest.gold import hist_specs as hs, registry_events as events  # noqa: E402


def main() -> int:
    events.require("research_decision", hs.NAME)
    events.require("dataset_acquisition_registration", db.ACQ_NAME)
    k = db.key()
    cond = requests.get(f"{db.BASE}/metadata.get_dataset_condition", auth=(k, ""), timeout=60,
                        params={"dataset": hs.DATASET, "start_date": hs.PARTITIONS["warm_up"][0], "end_date": hs.PARTITIONS["validation"][1]})
    if cond.status_code != 200:
        raise SystemExit(f"⚠️ dataset condition: HTTP {cond.status_code}")
    rows = cond.json()
    db.EVID.mkdir(parents=True, exist_ok=True)
    (db.EVID / "dataset_condition_history.json").write_text(json.dumps(rows, indent=1) + "\n")
    bad = sorted(r["date"] for r in rows if r.get("condition") != "available")
    print(f"dataset condition: {len(rows)} days, not 'available': {len(bad)}")
    for q in [x for x in db.requests_plan() if x["purpose"] == "history"]:
        hs.assert_request_allowed(q["sessions"][0], q["sessions"][1], "history")
        target = db.DATA / "raw" / "history" / f"{q['schema']}_{q['sessions'][0]}_{q['sessions'][1]}.csv"
        if target.exists():
            print(f"  exists, not re-requested: {target.name}")
            continue
        resp = requests.post(f"{db.BASE}/timeseries.get_range", auth=(k, ""), timeout=600, stream=True,
                             data={"dataset": hs.DATASET, "symbols": ",".join(q["symbols"]), "schema": q["schema"], "start": q["start"], "end": q["end"],
                                   "stype_in": "raw_symbol", "encoding": "csv", "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"})
        if resp.status_code not in (200, 206):
            raise SystemExit(f"⚠️ history {q['schema']} {q['sessions']}: HTTP {resp.status_code} {resp.text[:200]}")
        h = hashlib.sha256()
        with target.open("wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)
                h.update(chunk)
        receipt = {"purpose": "history", "schema": q["schema"], "symbols": q["symbols"], "start": q["start"], "end": q["end"], "bytes": target.stat().st_size,
                   "sha256": h.hexdigest(), "http_status": resp.status_code, "x_warning": resp.headers.get("x-warning"),
                   "fetched_at": datetime.now(timezone.utc).isoformat(), "acquisition": db.ACQ_NAME, "fetcher": "scripts/gold/databento_fetch_continue.py"}
        events.record("dataset_acquisition_receipt", f"{db.ACQ_NAME}-history-{q['schema']}-{q['sessions'][0]}", {"instrument": "MGC", **receipt},
                      source="scripts/gold/databento_fetch_continue.py")
        print(f"  ✅ {q['schema']} {q['sessions'][0]}..{q['sessions'][1]}: {receipt['bytes']:,} bytes, HTTP {resp.status_code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
