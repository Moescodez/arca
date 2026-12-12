#!/usr/bin/env python3
"""F1 DELAYED OUT-OF-SAMPLE REPLAY runner (forward MGC sessions from 2026-11-02; the sealed holdout is never read).

    .venv/bin/python scripts/gold/f1_delayed_replay.py register   # once: preregister protocol and the forward trial
    .venv/bin/python scripts/gold/f1_delayed_replay.py collect    # incremental forward MGC minutes and calendar (13 s spacing)
    .venv/bin/python scripts/gold/f1_delayed_replay.py replay     # chronological: forecast from pre-08:20 data, then score
    .venv/bin/python scripts/gold/f1_delayed_replay.py status     # running scorecard
    .venv/bin/python scripts/gold/f1_delayed_replay.py daily      # collect, replay, status (what the schedule runs)
"""
from __future__ import annotations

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

import forward_journal as fwd  # noqa: E402  (frozen inputs only)
from src.backtest.gold import contracts as gc, delayed_replay as dr, f1_spec, forecast_journal as fj, quality, registry_events as events, sessions, specs  # noqa: E402
from src.backtest.gold.session_engine import ET  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

FWD = ROOT / "data/futures/gold_mgc_v1/forward"
B = "https://api.massive.com/futures/v1"
FIRST = specs.PARTITIONS["forward"][0]
CONFIRM_AT = 120
TRIAL = "TF-GOLD-F1-MAGNITUDE-FORWARD-REPLAY-v2"   # v1 superseded before any forecast (release calendar)
STATUS = ROOT / "reports/futures/claude_research/gold_f1_forward_replay_v2/scorecard.json"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read_gz(p):
    with gzip.open(p, "rt") as h:
        return json.load(h)


def register():
    freeze, _, extra = fwd.frozen_inputs()
    payload = {"instrument": "MGC", "label": dr.LABEL, "module_sha256": sha(dr.__file__), "runner_sha256": sha(__file__), "f1_freeze": freeze, **extra,
               "partition": f"forward sessions from {FIRST}; holdout never read", "model": "F1 frozen 2026-11-04; no retraining or adjustment",
               "order": "Per session: forecast from minutes before the simulated 08:20 ET cutoff, recorded with its input hash, then the outcome",
               "eligibility": "As F1: not a roll session, not an early close or halt, overnight and horizon coverage >= 98% with no gap > 5 minutes, 20 earlier covered sessions",
               "primary": f"Magnitude squared log-range error vs M1, M2, M3; one-sided DM (Newey-West 5 lags), Holm across 3; confirmatory test once, on the first {CONFIRM_AT} scored sessions",
               "interim": "Scorecards before then are descriptive; no early stopping or claim", "secondary": "Direction Brier and accuracy, descriptive",
               "honesty": "Forecasts are generated after the real-world horizon ends; never presented as real-time predictions",
               "approved": "owner, 2026-11-04 (option C); v2 release calendar owner approved 2026-11-05",
               "release_calendar": "GOLD-RELEASE-CALENDAR-v2", "supersedes": "GOLD-F1-DELAYED-REPLAY-v1 (no forecast produced)"}
    events.record("research_decision", dr.VERSION, payload, source="src/backtest/gold/delayed_replay.py")
    if not any(r.get("strategy_id") == TRIAL for r in registry.read_registry()):
        registry.register_experiment(hypothesis=f"The frozen F1 magnitude model beats M1, M2 and M3 on the first {CONFIRM_AT} forward MGC sessions (delayed out-of-sample replay)",
                                     strategy_id=TRIAL, spec_sha256=f1_spec.spec_sha256(), parameters={"plan_sha256": events.digest(payload), "confirm_at": CONFIRM_AT},
                                     instrument="MGC", timeframe="08:20 ET decision, 08:20-13:30 horizon", partition="gold_mgc_forward_from_2026-11-02",
                                     status="REGISTERED_PREREGISTERED_FORECAST", timestamp=datetime.now(timezone.utc).isoformat(), source="scripts/gold/f1_delayed_replay.py")
    print("✅ Registered", dr.VERSION, "and", TRIAL)


def require():
    rec = events.require("research_decision", dr.VERSION)["payload"]
    if rec["module_sha256"] != sha(dr.__file__) or rec["runner_sha256"] != sha(__file__):
        raise SystemExit("⚠️ Replay code differs from the registered version")
    return rec


def collect():
    from dotenv import dotenv_values
    from src.backtest.futures_acquisition import MassiveClient
    require()
    client = MassiveClient(dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY"))
    today = date.today()
    listing = client.get(f"{B}/contracts", {"product_code": "MGC", "date": today.isoformat(), "limit": 1000}).get("results") or []
    outs = sorted({r["ticker"] for r in listing if gc.OUTRIGHT.fullmatch(r["ticker"]) and r["ticker"][3] in specs.LIQUID_MONTHS},
                  key=lambda t: gc.parse_outright(t, today.year))[:2]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    first_ns = pd.Timestamp(f"{(pd.Timestamp(FIRST) - pd.Timedelta(days=1)).date()} 18:00", tz=ET).tz_convert("UTC").value
    written = []
    for t in outs:
        have = [int(r["window_start"]) for p in (FWD / "raw" / t).glob("*_page_*.json.gz") for r in (read_gz(p).get("results") or [])]
        url, params, page = f"{B}/aggs/{t}", {"resolution": "1min", "window_start.gte": (max(have) + 1) if have else first_ns, "limit": 50000, "sort": "window_start.asc"}, 1
        while url:
            payload = client.get(url, params)
            rows = payload.get("results") or []
            if any(str(r.get("session_end_date")) < FIRST for r in rows):
                raise specs.SealedPartitionError(f"{t} returned a session before {FIRST}")
            if rows:
                p = FWD / "raw" / t / f"{stamp}_page_{page:04d}.json.gz"
                p.parent.mkdir(parents=True, exist_ok=True)
                with gzip.open(p, "wt") as h:
                    json.dump(payload, h)
                written.append(p)
            url, params, page = payload.get("next_url"), None, page + 1
    sched = []
    url, params = f"{B}/schedules", {"product_code": "MGC", "session_end_date.gte": FIRST, "session_end_date.lte": (today + pd.Timedelta(days=7)).isoformat(), "limit": 1000}
    while url:
        payload = client.get(url, params)
        sched += payload.get("results") or []
        url, params = payload.get("next_url"), None
    sp = FWD / "metadata" / f"schedules_{stamp}.json.gz"
    sp.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(sp, "wt") as h:
        json.dump(sched, h)
    events.record("dataset_acquisition_receipt", f"GOLD-MGC-FORWARD-REPLAY-COLLECT-{stamp}", {"instrument": "MGC", "partition": "forward", "contracts": outs,
                  "files": {str(p.relative_to(ROOT)): sha(p) for p in written + [sp]}}, source="scripts/gold/f1_delayed_replay.py")
    print(f"📥 {len(written)} new pages for {outs}; calendar {len(sched)} events")


def snapshot():
    frames = {}
    for p in sorted(FWD.glob("raw/*/*_page_*.json.gz")):
        rows = read_gz(p).get("results") or []
        if rows:
            frames.setdefault(p.parent.name, []).append(pd.DataFrame(rows))
    data = {t: pd.concat(v).drop_duplicates("window_start").sort_values("window_start").reset_index(drop=True) for t, v in frames.items()}
    for t, f in data.items():
        v = quality.validate_bars(f, t)
        if not v["admitted"]:
            raise SystemExit(f"⚠️ forward {t} failed validation: {v['errors']}")
    sched_files = sorted(FWD.glob("metadata/schedules_*.json.gz"))
    cal = sessions.session_table(read_gz(sched_files[-1])).set_index("session") if sched_files else pd.DataFrame()
    days = sorted({s for f in data.values() for s in f.session_end_date.astype(str) if s >= FIRST})
    year = date.today().year
    cons = sorted([gc.Contract(t, *gc.parse_outright(t, year), gc.first_notice_day(*gc.parse_outright(t, year))) for t in data], key=lambda c: (c.year, c.month))
    vol = {(s, t): float(v) for t, f in data.items() for s, v in f.groupby(f.session_end_date.astype(str)).volume.sum().items()}
    parts, table = [], []
    for row in gc.select_front(days, vol, cons):
        s, c = row["session"], row["contract"]
        if c is None:
            continue
        lo = pd.Timestamp(f"{(pd.Timestamp(s) - pd.Timedelta(days=1)).date()} 18:00", tz=ET).tz_convert("UTC").value
        hi = pd.Timestamp(f"{s} 17:00", tz=ET).tz_convert("UTC").value
        f = data[c][(data[c].session_end_date.astype(str) == s) & (data[c].window_start >= lo) & (data[c].window_start < hi)]
        parts.append(pd.DataFrame({"ts_ns": f.window_start.astype("int64").values, "session": s, "contract": c, "open": f.open.values,
                                   "high": f.high.values, "low": f.low.values, "close": f.close.values, "volume": f.volume.values}))
        known = s in cal.index
        table.append({"session": s, "roll_event": bool(row["roll_event"]), "calendar_known": known,
                      "calendar_ok": bool(known and cal.loc[s, "window_eligible"] and not cal.loc[s, "early_close"])})
    return pd.concat(parts, ignore_index=True), pd.DataFrame(table)


def replay():
    rec = require()
    freeze, coef, extra = fwd.frozen_inputs()
    frame, table = snapshot()
    verdict = next(r["outcome"]["verdict"] for r in registry.read_registry() if r["event_type"] == "experiment_outcome" and r.get("strategy_id") == f1_spec.TRIAL_DIRECTION)
    done = {r["session"] for r in fj.read(dr.PATH) if r["kind"] == "FORECAST"}
    skipped = {}
    for t in table.itertuples():
        s = t.session
        if s in done:
            continue
        horizon_end = pd.Timestamp(f"{s} 13:30", tz=ET).tz_convert("UTC").value
        if frame[frame.session == s].ts_ns.max() < horizon_end:   # outcome not yet in the feed: wait for a later run
            break
        if t.roll_event or not t.calendar_known or not t.calendar_ok:
            skipped[s] = "ROLL" if t.roll_event else "CALENDAR_UNKNOWN" if not t.calendar_known else "EARLY_CLOSE_OR_HALT"
            continue
        f, why = dr.forecast_record(frame, table, s, coef, freeze, extra, verdict)
        if f is None:
            skipped[s] = why
            continue
        frow = fj._append(f, dr.PATH)           # forecast recorded first ...
        fj._append(dr.outcome_record(frame, table, frow), dr.PATH)   # ... then the outcome is loaded and scored
        print(f"🧭 {s}: forecast range {f['magnitude']['expected_range_price']:.1f}, scored")
    covered = sum(1 for s in table.session if dr.ff.horizon_stats(dr.Market(frame[frame.session == s], table[table.session == s]), s) is not None)
    print(json.dumps({"forward_sessions_collected": len(table), "sessions_with_full_horizon": covered, "skipped_this_run": skipped,
                      "history_needed_before_first_forecast": 20}, indent=1))


def status():
    rows = fj.read(dr.PATH)
    card = dr.scorecard(rows, CONFIRM_AT)
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps(card, indent=2, default=float) + "\n")
    print(json.dumps(card, indent=1, default=float))


def daily():
    collect(); replay(); status()


if __name__ == "__main__":
    {"register": register, "collect": collect, "replay": replay, "status": status, "daily": daily}[sys.argv[1]]()
