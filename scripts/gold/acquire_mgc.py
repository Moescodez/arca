"""Register, then download MGC outright minute bars for permitted partitions only.

Default: warm-up and development. Validation and the sealed holdout are refused here;
each needs its own registered acquisition later. Contract metadata and the session
calendar (no prices) are fetched for the whole plan so readiness can be checked.

    .venv/bin/python scripts/gold/acquire_mgc.py --plan     # show requests, register nothing
    .venv/bin/python scripts/gold/acquire_mgc.py            # register, download, receipt
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from dotenv import dotenv_values  # noqa: E402

from src.backtest.futures_acquisition import MassiveClient  # noqa: E402
from src.backtest.gold import contracts as gc, registry_events as events, sessions, specs  # noqa: E402

B = "https://api.massive.com/futures/v1"
DATA = ROOT / "data/futures/gold_mgc_v1"
META = DATA / "metadata"
PERMITTED = ("warmup", "development")
NAME = "GOLD-MGC-ACQUISITION-WARMUP-DEV-v1"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_gz(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    with gzip.open(tmp, "wt", encoding="utf-8") as h:
        json.dump(payload, h, separators=(",", ":"))
    tmp.replace(path)


def read_gz(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as h:
        return json.load(h)


def paged(client, url, params):
    rows = []
    while url:
        payload = client.get(url, params)
        rows += payload.get("results") or []
        nxt = payload.get("next_url")
        url, params = (nxt, None) if nxt else (None, None)
    return rows


def metadata(client) -> tuple[list, list]:
    """Contract listings on the first of each month, and the whole plan's session calendar. No prices."""
    cpath, spath = META / "contracts.json.gz", META / "schedules.json.gz"
    if cpath.exists() and spath.exists():
        return read_gz(cpath), read_gz(spath)
    start, end = specs.PARTITIONS["warmup"][0], specs.PARTITIONS["sealed_holdout"][1]
    listing = []
    for month in pd.date_range("2024-11-01", end, freq="MS"):
        listing += paged(client, f"{B}/contracts", {"product_code": "MGC", "date": month.date().isoformat(), "limit": 1000})
    outrights = {r["ticker"]: {k: r.get(k) for k in ("ticker", "first_trade_date", "last_trade_date", "name")}
                 for r in listing if gc.OUTRIGHT.fullmatch(str(r.get("ticker", "")))}
    schedule = paged(client, f"{B}/schedules", {"product_code": "MGC", "session_end_date.gte": start,
                                                "session_end_date.lte": end, "limit": 1000, "sort": "session_end_date.asc"})
    write_gz(cpath, sorted(outrights.values(), key=lambda r: r["last_trade_date"] or ""))
    write_gz(spath, schedule)
    return read_gz(cpath), read_gz(spath)


def build_requests(contract_meta, schedule) -> dict:
    table = sessions.session_table(schedule)
    start, end = specs.PARTITIONS[PERMITTED[0]][0], specs.PARTITIONS[PERMITTED[-1]][1]
    specs.assert_permitted(start, end, PERMITTED)
    in_plan = table[(table.session >= start) & (table.session <= end) & table.open_utc.notna()]
    calendar_floor = table.session.min()
    if calendar_floor > start:
        # No exchange calendar before the floor: start at 18:00 ET on the day before the first permitted session.
        first_open = pd.Timestamp(f"{(date.fromisoformat(start) - pd.Timedelta(days=1)).isoformat()} 18:00", tz=sessions.ET).tz_convert("UTC")
    else:
        first_open = pd.Timestamp(in_plan.iloc[0].open_utc)
    last_close = pd.Timestamp(in_plan.iloc[-1].close_utc)
    trade_days = set(pd.to_datetime(table.session).dt.date)
    holidays = [d.date() for d in pd.bdate_range(calendar_floor, specs.PARTITIONS["sealed_holdout"][1]) if d.date() not in trade_days]
    chosen = gc.liquid_contracts(contract_meta, date.fromisoformat(start), date.fromisoformat(end), holidays)
    reqs = []
    for c, first, last in gc.download_windows(chosen, date.fromisoformat(start), date.fromisoformat(end)):
        lo = max(first_open, pd.Timestamp(first.isoformat(), tz="UTC") - pd.Timedelta(hours=6))
        hi = min(last_close, pd.Timestamp(last.isoformat(), tz="UTC") + pd.Timedelta(hours=22))
        reqs.append({"ticker": c.ticker, "first_notice": c.first_notice.isoformat(), "last_trade": str(c.last_trade),
                     "gte_ns": int(lo.value), "lt_ns": int(hi.value), "gte_utc": lo.isoformat(), "lt_utc": hi.isoformat()})
    return {"name": NAME, "instrument": "MGC", "partitions": list(PERMITTED), "session_range": [start, end],
            "plan_sha256": specs.plan_sha256(), "contract_metadata_sha256": events.digest(contract_meta),
            "schedule_sha256": events.digest(schedule), "holidays_from_calendar": [h.isoformat() for h in holidays],
            "calendar_floor": calendar_floor,
            "pre_floor_rule": "Sessions before the calendar floor have no exchange calendar. They are admitted only with all 390 window minutes present, flagged calendar_unavailable; FND there uses weekdays",
            "requests": reqs, "resolution": "1min", "endpoint": "/futures/v1/aggs/{ticker}"}


def download(client, req) -> dict:
    folder = DATA / "raw" / req["ticker"]
    done = folder / "complete.json"
    if done.exists():
        return json.loads(done.read_text())
    url, params, page = f"{B}/aggs/{req['ticker']}", {"resolution": "1min", "window_start.gte": req["gte_ns"],
                                                     "window_start.lt": req["lt_ns"], "limit": 50000, "sort": "window_start.asc"}, 1
    while url:
        payload = client.get(url, params)
        rows = payload.get("results") or []
        outside = {r.get("session_end_date") for r in rows if specs.partition_of(str(r.get("session_end_date"))) not in PERMITTED}
        if outside - {None}:
            raise specs.SealedPartitionError(f"{req['ticker']} returned sessions outside the permitted partitions: {sorted(outside)[:5]}")
        write_gz(folder / f"page_{page:04d}.json.gz", payload)
        print(f"📥 {req['ticker']} page {page}: {len(rows)} bars", flush=True)
        url, params, page = payload.get("next_url"), None, page + 1
    pages = sorted(folder.glob("page_*.json.gz"))
    receipt = {"ticker": req["ticker"], "pages": len(pages), "raw_sha256": {p.name: sha(p) for p in pages},
               "completed_at": datetime.now(timezone.utc).isoformat()}
    done.write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    events.require("research_decision", specs.PARTITION_PLAN_NAME)
    client = MassiveClient(dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY"))
    contract_meta, schedule = metadata(client)
    plan = build_requests(contract_meta, schedule)
    if args.plan:
        print(json.dumps({k: v for k, v in plan.items() if k != "holidays_from_calendar"}, indent=1))
        return 0
    events.record("dataset_acquisition_registration", NAME, plan, source="scripts/gold/acquire_mgc.py")
    receipts = [download(client, r) for r in plan["requests"]]
    events.record("dataset_acquisition_receipt", NAME + "-RECEIPT", {"instrument": "MGC", "registration": NAME,
                                                                      "receipts": receipts}, source="scripts/gold/acquire_mgc.py")
    print(f"✅ {len(receipts)} contracts, {sum(r['pages'] for r in receipts)} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
