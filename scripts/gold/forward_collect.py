#!/usr/bin/env python3
"""Gated MGC forward collection for the frozen forecast journal (GOLD-FORECAST-JOURNAL-v1).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/forward_collect.py          # collect and validate
    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/forward_collect.py --check  # validate stored forward data only

This replaces the frozen journal's `collect` step, which has no gate. The frozen runner is left unchanged because its
hash is part of the frozen record. The journal's `forecast`, `score` and `status` steps read what this writes, in the
same file layout. Before any request, the run checks:

1. the frozen journal still matches its frozen record;
2. an explicit `forward_collection_authorization` covers MGC from Massive for the requested range
   (`src/data_acquisition/forward_collection.py`). The 2026-H2 rule in `protected.py` is unchanged, and the sealed
   holdout can never be opened;
3. free disk is at least the 5 GiB hard stop.

Every returned row must fall in forward sessions up to today, or the run aborts. Receipts record the authorization,
and the stored data is marked as not authorized for research use.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import pandas as pd  # noqa: E402

from src.backtest.gold import contracts as gc, quality, registry_events as events, session_engine as se, specs  # noqa: E402
from src.data_acquisition import forward_collection as fc  # noqa: E402

FWD = ROOT / "data/futures/gold_mgc_v1/forward"
FIRST_SESSION = specs.PARTITIONS["forward"][0]
B = "https://api.massive.com/futures/v1"
SOURCE = "massive"
HARD_STOP_GIB = 5.0
COLLECTOR_VERSION = "GOLD-MGC-FORWARD-COLLECT-GATED-v1"


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def redact(text: str, key: str | None) -> str:
    text = re.sub(r"(apiKey=)[^&\s'\"]+", r"\1***", str(text))
    return text.replace(key, "***") if key else text


def free_gib() -> float:
    return shutil.disk_usage(ROOT).free / 2**30


def verify_frozen_journal() -> None:
    import forward_journal as fj_runner
    fj_runner.require_frozen()


def stored(conflicts: list | None = None) -> dict[str, pd.DataFrame]:
    """All stored forward minutes by contract, first-stored value kept (point-in-time, as the frozen readers do).
    A minute later re-delivered with different values is a vendor revision: reported, never silently overwritten."""
    frames: dict[str, list] = {}
    for p in sorted(FWD.glob("raw/*/*_page_*.json.gz")):
        with gzip.open(p, "rt") as h:
            rows = json.load(h).get("results") or []
        if rows:
            frames.setdefault(p.parent.name, []).append(pd.DataFrame(rows))
    out = {}
    for t, v in frames.items():
        f = pd.concat(v)
        cols = [c for c in ("open", "high", "low", "close", "volume") if c in f]
        if conflicts is not None:
            n = f.drop_duplicates(["window_start", *cols]).window_start.duplicated().sum()
            if n:
                conflicts.append({"contract": t, "vendor_revised_minutes": int(n), "kept": "first-stored (point-in-time)"})
        out[t] = f.drop_duplicates("window_start").sort_values("window_start").reset_index(drop=True)
    return out


def check() -> dict:
    """Quality of the stored forward data: partition, bar validation, duplicates, session boundaries, calendar,
    front contract and rolls, recency class. Forward data lives only under data/futures/gold_mgc_v1/forward and is never
    part of an admitted development snapshot."""
    conflicts: list = []
    data = stored(conflicts)
    today = datetime.now(timezone.utc).date().isoformat()
    out = {}
    for t, f in data.items():
        s = f.session_end_date.astype(str)
        if (s < FIRST_SESSION).any() or (s > today).any():
            raise SystemExit(f"⚠️ {t}: stored rows outside forward sessions {FIRST_SESSION}..{today}")
        v = quality.validate_bars(f, t)
        # every bar must sit inside its session: 18:00 ET of the previous day up to 17:00 ET of session_end_date
        lo = pd.to_datetime(s) - pd.Timedelta(days=1)
        start = (lo.dt.tz_localize(se.ET) + pd.Timedelta(hours=18)).dt.tz_convert("UTC").dt.as_unit("ns").astype("int64")
        end = (pd.to_datetime(s).dt.tz_localize(se.ET) + pd.Timedelta(hours=17)).dt.tz_convert("UTC").dt.as_unit("ns").astype("int64")
        outside = int(((f.window_start < start) | (f.window_start >= end)).sum())
        latest = int(f.window_start.max())
        out[t] = {"bars": len(f), "sessions": int(s.nunique()), "first_session": s.min(), "last_session": s.max(),
                  "latest_minute": se.iso(latest), "bars_outside_session_window": outside,
                  "admitted": bool(v["admitted"]) and outside == 0, "errors": v.get("errors")}
    sessions = sorted({x for f in data.values() for x in f.session_end_date.astype(str)})
    sched = sorted(FWD.glob("metadata/schedules_*.json.gz"))
    calendar = {}
    if sched:
        from src.backtest.gold import sessions as gs
        with gzip.open(sched[-1], "rt") as h:
            table = gs.session_table(json.load(h)).set_index("session")
        traded = [x for x in sessions]
        calendar = {"file": sched[-1].name, "calendar_sessions": int(len(table)),
                    "data_sessions_missing_from_calendar": [x for x in traded if x not in table.index],
                    "calendar_sessions_without_data": [x for x in table.index if x not in traded and x <= today],
                    "early_close_or_ineligible": [x for x in traded if x in table.index and (not table.loc[x, "window_eligible"] or table.loc[x, "early_close"])]}
    year = date.today().year
    cons = sorted([gc.Contract(t, *gc.parse_outright(t, year), gc.first_notice_day(*gc.parse_outright(t, year))) for t in data],
                  key=lambda c: (c.year, c.month))
    vol = {(x, t): float(v) for t, f in data.items() for x, v in f.groupby(f.session_end_date.astype(str)).volume.sum().items()}
    fronts = gc.select_front(sessions, vol, cons) if sessions else []
    lag = (datetime.now(timezone.utc).timestamp() * 1e9 - max(int(f.window_start.max()) for f in data.values())) / 6e10 if data else None
    return {"contracts": out, "forward_sessions": len(sessions), "sessions": sessions, "vendor_revisions": conflicts,
            "calendar": calendar, "front_by_session": {r["session"]: r["contract"] for r in fronts},
            "roll_events": [r["session"] for r in fronts if r["roll_event"]],
            "recency": {"lag_minutes": round(lag, 1) if lag is not None else None,
                        "class": "DELAYED_8H_FUTURES_BASIC" if lag and lag > 60 else "NEAR_REAL_TIME"},
            "research_use": fc.RESEARCH_USE, "free_gib": round(free_gib(), 2)}


def collect() -> int:
    from dotenv import dotenv_values
    from src.backtest.futures_acquisition import MassiveClient
    verify_frozen_journal()
    today = datetime.now(timezone.utc).date()
    auth = fc.assert_collection_authorized("MGC", SOURCE, date.fromisoformat(FIRST_SESSION), today)
    if free_gib() < HARD_STOP_GIB:
        raise SystemExit(f"⛔ disk hard stop: {free_gib():.2f} GiB free < {HARD_STOP_GIB} GiB")
    key = dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY")
    client = MassiveClient(key)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    written: list[Path] = []
    try:
        listing = client.get(f"{B}/contracts", {"product_code": "MGC", "date": today.isoformat(), "limit": 1000}).get("results") or []
        outrights = sorted({r["ticker"] for r in listing if gc.OUTRIGHT.fullmatch(r["ticker"]) and r["ticker"][3] in specs.LIQUID_MONTHS},
                           key=lambda t: gc.parse_outright(t, today.year))[:2]
        start = pd.Timestamp(f"{(pd.Timestamp(FIRST_SESSION) - pd.Timedelta(days=1)).date()} 18:00", tz=se.ET).tz_convert("UTC").value
        have = stored()
        for t in outrights:
            gte = int(have[t].window_start.max()) + 1 if t in have else start   # incremental: only minutes not yet stored
            url, params, page = f"{B}/aggs/{t}", {"resolution": "1min", "window_start.gte": gte, "limit": 50000, "sort": "window_start.asc"}, 1
            while url:
                payload = client.get(url, params)
                rows = payload.get("results") or []
                bad = [r.get("session_end_date") for r in rows
                       if not (FIRST_SESSION <= str(r.get("session_end_date")) <= today.isoformat())]
                if bad:
                    raise specs.SealedPartitionError(f"{t} returned sessions outside the forward partition: {sorted(set(map(str, bad)))[:3]}")
                if rows:
                    p = FWD / "raw" / t / f"{stamp}_page_{page:04d}.json.gz"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    with gzip.open(p, "wt") as h:
                        json.dump(payload, h)
                    written.append(p)
                url, params, page = payload.get("next_url"), None, page + 1
            print(f"📥 {t}: {sum(1 for p in written if p.parent.name == t)} new pages")
        # exchange calendar for the forward sessions so far (metadata, not prices); never beyond today
        sched, url, params = [], f"{B}/schedules", {"product_code": "MGC", "session_end_date.gte": FIRST_SESSION,
                                                   "session_end_date.lte": today.isoformat(), "limit": 1000}
        while url:
            payload = client.get(url, params)
            sched += payload.get("results") or []
            url, params = payload.get("next_url"), None
        if any(not (FIRST_SESSION <= str(r.get("session_end_date")) <= today.isoformat()) for r in sched):
            raise specs.SealedPartitionError("calendar returned sessions outside the forward partition")
        sp = FWD / "metadata" / f"schedules_{stamp}.json.gz"
        sp.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(sp, "wt") as h:
            json.dump(sched, h)
        written.append(sp)
        print(f"🗓  calendar: {len(sched)} events")
    except Exception as exc:  # never let a URL carrying the key reach a log
        msg = redact(exc, key)
        if written:   # an interrupted run keeps provenance for what it stored; the next run resumes from the last minute
            events.record("dataset_acquisition_receipt", f"GOLD-MGC-FORWARD-GATED-COLLECT-{stamp}-PARTIAL",
                          {"instrument": "MGC", "partition": "forward", "status": "INTERRUPTED", "error": msg[:300],
                           "collector": COLLECTOR_VERSION, "collector_sha256": sha(__file__), "authorization": auth["name"],
                           "authorization_event_id": auth["event_id"], "research_use": fc.RESEARCH_USE,
                           "files": {str(p.relative_to(ROOT)): sha(p) for p in written}},
                          source="scripts/gold/forward_collect.py")
        raise SystemExit(f"⚠️ collection failed after {len(written)} pages (receipt recorded; rerun resumes): {msg}") from None
    events.record("dataset_acquisition_receipt", f"GOLD-MGC-FORWARD-GATED-COLLECT-{stamp}",
                  {"instrument": "MGC", "partition": "forward", "contracts": outrights, "calendar_events": len(sched), "collector": COLLECTOR_VERSION,
                   "collector_sha256": sha(__file__), "authorization": auth["name"],
                   "authorization_event_id": auth["event_id"], "research_use": fc.RESEARCH_USE,
                   "files": {str(p.relative_to(ROOT)): sha(p) for p in written}},
                  source="scripts/gold/forward_collect.py")
    report = check()
    report.pop("sessions")
    print(json.dumps(report, indent=1, default=str))
    ok = all(c["admitted"] for c in report["contracts"].values())
    return 0 if ok else 2


if __name__ == "__main__":
    if "--check" in sys.argv:
        print(json.dumps(check(), indent=1, default=str))
        raise SystemExit(0)
    raise SystemExit(collect())
