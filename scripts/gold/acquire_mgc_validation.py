"""Register, download and admit MGC outrights for the validation partition only (session dates 2026-01-02 to 2026-06-30).

Same contract, roll (v2) and full-session rules as warm-up/development. The downloader refuses any page holding a
session outside validation, so the sealed holdout (from 2026-07-01) is never written. Bars go to
data/futures/gold_mgc_v1/validation/, separate from development. F1 coefficients must already be frozen.

    .venv/bin/python scripts/gold/acquire_mgc_validation.py --plan
    .venv/bin/python scripts/gold/acquire_mgc_validation.py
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
sys.path.insert(0, str(ROOT / "scripts/gold"))

import pandas as pd  # noqa: E402
from dotenv import dotenv_values  # noqa: E402

import acquire_mgc as base  # noqa: E402
from src.backtest.futures_acquisition import MassiveClient  # noqa: E402
from src.backtest.gold import contracts as gc, f1_spec, quality, registry_events as events, sessions, specs  # noqa: E402

PERMITTED = ("validation",)
NAME = "GOLD-MGC-ACQUISITION-VALIDATION-v1"
ADMISSION = "GOLD-MGC-ADMISSION-VALIDATION-FULL-SESSION-v1"
DATA = ROOT / "data/futures/gold_mgc_v1/validation"
OUT = ROOT / "reports/futures/claude_research/gold_mgc_validation_v1"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def build(contract_meta, schedule):
    table = sessions.session_table(schedule)
    start, end = specs.PARTITIONS["validation"]
    specs.assert_permitted(start, end, PERMITTED)
    plan_t = table[(table.session >= start) & (table.session <= end) & table.open_utc.notna()]
    first_open, last_close = pd.Timestamp(plan_t.iloc[0].open_utc), pd.Timestamp(plan_t.iloc[-1].close_utc)
    trade_days = set(pd.to_datetime(table.session).dt.date)
    holidays = [d.date() for d in pd.bdate_range(table.session.min(), specs.PARTITIONS["sealed_holdout"][1]) if d.date() not in trade_days]
    chosen = gc.liquid_contracts(contract_meta, date.fromisoformat(start), date.fromisoformat(end), holidays)
    reqs = []
    for c, first, last in gc.download_windows(chosen, date.fromisoformat(start), date.fromisoformat(end)):
        lo = max(first_open, pd.Timestamp(first.isoformat(), tz="UTC") - pd.Timedelta(hours=6))
        hi = min(last_close, pd.Timestamp(last.isoformat(), tz="UTC") + pd.Timedelta(hours=22))
        reqs.append({"ticker": c.ticker, "first_notice": c.first_notice.isoformat(), "gte_ns": int(lo.value), "lt_ns": int(hi.value),
                     "gte_utc": lo.isoformat(), "lt_utc": hi.isoformat()})
    return {"name": NAME, "instrument": "MGC", "partitions": list(PERMITTED), "session_range": [start, end], "plan_sha256": specs.plan_sha256(),
            "contract_metadata_sha256": events.digest(contract_meta), "schedule_sha256": events.digest(schedule),
            "holidays_from_calendar": [h.isoformat() for h in holidays], "requests": reqs, "resolution": "1min",
            "purpose": "F1 one-shot validation (GOLD-F1-FORECAST-SPEC-v1); coefficients frozen before this acquisition",
            "licence": "Massive futures, personal non-business research, this Mac only (Market Data Terms rev. 2026-11-03)"}, table, holidays


def download(client, req):
    folder = DATA / "raw" / req["ticker"]
    done = folder / "complete.json"
    if done.exists():
        return json.loads(done.read_text())
    url, params, page = f"{base.B}/aggs/{req['ticker']}", {"resolution": "1min", "window_start.gte": req["gte_ns"], "window_start.lt": req["lt_ns"],
                                                          "limit": 50000, "sort": "window_start.asc"}, 1
    while url:
        payload = client.get(url, params)
        rows = payload.get("results") or []
        outside = {r.get("session_end_date") for r in rows if specs.partition_of(str(r.get("session_end_date"))) not in PERMITTED} - {None}
        if outside:
            raise specs.SealedPartitionError(f"{req['ticker']} returned sessions outside validation: {sorted(outside)[:5]}")
        base.write_gz(folder / f"page_{page:04d}.json.gz", payload)
        print(f"📥 {req['ticker']} page {page}: {len(rows)} bars", flush=True)
        url, params, page = payload.get("next_url"), None, page + 1
    pages = sorted(folder.glob("page_*.json.gz"))
    receipt = {"ticker": req["ticker"], "pages": len(pages), "raw_sha256": {p.name: sha(p) for p in pages}, "completed_at": datetime.now(timezone.utc).isoformat()}
    done.write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def admit(plan, table, holidays, receipts):
    frames = {}
    for r in receipts:
        folder = DATA / "raw" / r["ticker"]
        rows = [x for p in sorted(folder.glob("page_*.json.gz")) for x in (base.read_gz(p).get("results") or [])]
        f = pd.DataFrame(rows).sort_values("window_start", kind="stable").reset_index(drop=True)
        v = quality.validate_bars(f, r["ticker"])
        if not v["admitted"]:
            raise SystemExit(f"⚠️ {r['ticker']} failed validation: {v['errors']}")
        frames[r["ticker"]] = f
    start, end = plan["session_range"]
    cal = table[(table.session >= start) & (table.session <= end) & table.open_utc.notna()].set_index("session")
    contracts = [gc.Contract(q["ticker"], *gc.parse_outright(q["ticker"], int(q["first_notice"][:4])), date.fromisoformat(q["first_notice"]))
                 for q in plan["requests"] if q["ticker"][3] in specs.LIQUID_MONTHS]
    volume = {(s, t): float(v) for t, f in frames.items() for s, v in f.groupby(f.session_end_date.astype(str)).volume.sum().items()}
    fronts = gc.select_front(cal.index.tolist(), volume, contracts, holidays)
    parts, summary = [], []
    for row in fronts:
        s, c = row["session"], row["contract"]
        if c is None or c not in frames:
            continue
        day = pd.Timestamp(s)
        lo = pd.Timestamp(f"{(day - pd.Timedelta(days=1)).date()} 18:00", tz=sessions.ET).tz_convert("UTC").value
        hi = pd.Timestamp(f"{day.date()} 17:00", tz=sessions.ET).tz_convert("UTC").value
        f = frames[c]
        f = f[(f.session_end_date.astype(str) == s) & (f.window_start >= lo) & (f.window_start < hi)].sort_values("window_start")
        summary.append({"session": s, "partition": specs.partition_of(s), "contract": c, "minutes": len(f), "roll_event": bool(row["roll_event"]),
                        "roll_reason": row["reason"], "calendar_reason": cal.loc[s, "reason"], "early_close": bool(cal.loc[s, "early_close"])})
        parts.append(pd.DataFrame({"ts_ns": f.window_start.astype("int64").values, "session": s, "contract": c, "open": f.open.values,
                                   "high": f.high.values, "low": f.low.values, "close": f.close.values, "volume": f.volume.values}))
    series = pd.concat(parts, ignore_index=True)
    if (series.session.map(specs.partition_of) != "validation").any():
        raise specs.SealedPartitionError("admitted series holds a non-validation session")
    snap = DATA / "normalized/MGC_front_full_session_validation_v1.csv.gz"
    snap.parent.mkdir(parents=True, exist_ok=True)
    series.to_csv(snap, index=False, compression="gzip", float_format="%.10g")
    OUT.mkdir(parents=True, exist_ok=True)
    s = pd.DataFrame(summary)
    s.to_csv(OUT / "admission_sessions.csv", index=False)
    rep = {"name": ADMISSION, "instrument": "MGC", "acquisition": NAME, "snapshot": str(snap.relative_to(ROOT)), "snapshot_sha256": sha(snap),
           "rows": int(len(series)), "sessions": int(len(s)), "first": s.session.min(), "last": s.session.max(), "roll_sessions": s[s.roll_event].session.tolist(),
           "early_close_or_halt": s[(s.early_close) | (s.calendar_reason == "window_not_fully_open")].session.tolist()}
    (OUT / "admission.json").write_text(json.dumps(rep, indent=2) + "\n")
    events.record("dataset_admission", ADMISSION, rep, source="scripts/gold/acquire_mgc_validation.py")
    return rep


def main():
    a = argparse.ArgumentParser(); a.add_argument("--plan", action="store_true"); args = a.parse_args()
    events.require("research_decision", f1_spec.NAME)
    contract_meta, schedule = base.read_gz(base.META / "contracts.json.gz"), base.read_gz(base.META / "schedules.json.gz")
    plan, table, holidays = build(contract_meta, schedule)
    if args.plan:
        print(json.dumps({k: plan[k] for k in ("session_range", "requests")}, indent=1, default=str)); return 0
    events.record("dataset_acquisition_registration", NAME, plan, source="scripts/gold/acquire_mgc_validation.py")
    client = MassiveClient(dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY"))
    receipts = [download(client, r) for r in plan["requests"]]
    events.record("dataset_acquisition_receipt", NAME + "-RECEIPT", {"instrument": "MGC", "registration": NAME, "receipts": receipts},
                  source="scripts/gold/acquire_mgc_validation.py")
    print(json.dumps(admit(plan, table, holidays, receipts), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
