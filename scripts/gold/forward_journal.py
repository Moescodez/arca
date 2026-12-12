#!/usr/bin/env python3
"""Forward MGC prediction journal runner (forward partition only: session dates from 2026-11-02).

    .venv/bin/python scripts/gold/forward_journal.py freeze     # once: register the journal version and its frozen inputs
    .venv/bin/python scripts/gold/forward_journal.py collect    # download new forward MGC minutes (13 s spacing)
    .venv/bin/python scripts/gold/forward_journal.py forecast   # today's 08:20 ET forecast; run between 08:20 and 13:30 ET after collect
    .venv/bin/python scripts/gold/forward_journal.py score      # outcomes for forecasts whose horizon has ended
    .venv/bin/python scripts/gold/forward_journal.py status     # journal size and running scorecard

History for the features comes only from forward sessions: the sealed holdout is never requested, so the first
forecast is made once 20 forward sessions with full horizons exist (about 2026-12-02). Not scheduled automatically.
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

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest.gold import contracts as gc, f1_eval, f1_features as ff, f1_spec, forecast_journal as fj, quality, registry_events as events, session_engine as se, specs  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

FWD = ROOT / "data/futures/gold_mgc_v1/forward"
F1 = ROOT / "reports/futures/claude_research/gold_f1_v1"
FIRST_SESSION = specs.PARTITIONS["forward"][0]
B = "https://api.massive.com/futures/v1"
FROZEN_NAME = fj.JOURNAL_VERSION


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def frozen_inputs():
    freeze = json.loads((F1 / "freeze.json").read_text())
    coef = json.loads((F1 / "coefficients.json").read_text())
    dev = json.loads((F1 / "development_rows.json").read_text())["rows"]
    resid = np.array([r["y_mag"] for r in dev]) - f1_eval.predict(coef, dev)["mag_model"]
    return freeze, coef, {"mag_resid_sd": float(resid.std(ddof=1)), "dev_atr_ratio_median": float(np.median([r["f4_atr_ratio"] for r in dev]))}


def freeze():
    freeze_, _, extra = frozen_inputs()
    payload = {"instrument": "MGC", "journal_module_sha256": sha(fj.__file__), "runner_sha256": sha(__file__), "f1_freeze": freeze_, **extra,
               "action_rule": fj.ACTION_RULE, "partition": f"forward, sessions from {FIRST_SESSION}",
               "history_rule": "Features use forward sessions only; the first forecast needs 20 forward sessions with full horizons. The holdout is never read",
               "timing_rule": "Inputs strictly before 08:20 ET; the record must be appended before 13:30 ET; latency after 08:20 recorded",
               "persona_rule": "Strategist note is a fixed template over the record's numbers; no rewriting, no invented confidence",
               "trading": "None. Paper journal only; broker execution disabled", "approved": "owner, 2026-11-04"}
    row = events.record("research_decision", FROZEN_NAME, payload, source="src/backtest/gold/forecast_journal.py")
    print(json.dumps({"frozen": row["event_checksum"][:16], **extra}, indent=1))


def require_frozen():
    rec = events.require("research_decision", FROZEN_NAME)["payload"]
    if rec["journal_module_sha256"] != sha(fj.__file__) or rec["runner_sha256"] != sha(__file__):
        raise SystemExit("⚠️ Journal code differs from the frozen version; a change needs a new journal version")
    return rec


def read_gz(p):
    with gzip.open(p, "rt") as h:
        return json.load(h)


def collect():
    from dotenv import dotenv_values
    from src.backtest.futures_acquisition import MassiveClient
    require_frozen()
    client = MassiveClient(dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY"))
    listing = client.get(f"{B}/contracts", {"product_code": "MGC", "date": date.today().isoformat(), "limit": 1000}).get("results") or []
    outrights = sorted({r["ticker"] for r in listing if gc.OUTRIGHT.fullmatch(r["ticker"]) and r["ticker"][3] in specs.LIQUID_MONTHS},
                       key=lambda t: gc.parse_outright(t, date.today().year))[:2]
    start = pd.Timestamp(f"{(pd.Timestamp(FIRST_SESSION) - pd.Timedelta(days=1)).date()} 18:00", tz=se.ET).tz_convert("UTC").value
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for t in outrights:
        url, params, page = f"{B}/aggs/{t}", {"resolution": "1min", "window_start.gte": start, "limit": 50000, "sort": "window_start.asc"}, 1
        while url:
            payload = client.get(url, params)
            rows = payload.get("results") or []
            if any(str(r.get("session_end_date")) < FIRST_SESSION for r in rows):
                raise specs.SealedPartitionError(f"{t} returned a session before {FIRST_SESSION}")
            p = FWD / "raw" / t / f"{stamp}_page_{page:04d}.json.gz"
            p.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(p, "wt") as h:
                json.dump(payload, h)
            url, params, page = payload.get("next_url"), None, page + 1
        print(f"📥 {t}: pages {page - 1}")
    events.record("dataset_acquisition_receipt", f"GOLD-MGC-FORWARD-COLLECT-{stamp}", {"instrument": "MGC", "partition": "forward", "contracts": outrights,
                  "files": {str(p.relative_to(ROOT)): sha(p) for p in sorted(FWD.glob(f"raw/*/{stamp}_page_*.json.gz"))}}, source="scripts/gold/forward_journal.py")
    latest = max(int(r["window_start"]) for t in outrights for p in FWD.glob(f"raw/{t}/{stamp}_page_*.json.gz") for r in (read_gz(p).get("results") or [{"window_start": 0}]))
    lag = (datetime.now(timezone.utc).timestamp() * 1e9 - latest) / 6e10 if latest else None
    print(json.dumps({"latest_minute": se.iso(latest) if latest else None, "data_lag_minutes": round(lag, 1) if lag is not None else None}))


def market():
    frames = {}
    for p in sorted(FWD.glob("raw/*/*_page_*.json.gz")):
        rows = read_gz(p).get("results") or []
        if rows:
            frames.setdefault(p.parent.name, []).append(pd.DataFrame(rows))
    if not frames:
        raise SystemExit("⚠️ No forward data collected yet")
    data = {t: pd.concat(v).drop_duplicates("window_start").sort_values("window_start").reset_index(drop=True) for t, v in frames.items()}
    for t, f in data.items():
        v = quality.validate_bars(f, t)
        if not v["admitted"]:
            raise SystemExit(f"⚠️ forward {t} failed validation: {v['errors']}")
    sessions = sorted({s for f in data.values() for s in f.session_end_date.astype(str) if s >= FIRST_SESSION})
    contracts = [gc.Contract(t, *gc.parse_outright(t, date.today().year), gc.first_notice_day(*gc.parse_outright(t, date.today().year))) for t in sorted(data)]
    contracts.sort(key=lambda c: (c.year, c.month))
    volume = {(s, t): float(v) for t, f in data.items() for s, v in f.groupby(f.session_end_date.astype(str)).volume.sum().items()}
    fronts = gc.select_front(sessions, volume, contracts)
    parts, table = [], []
    for row in fronts:
        s, c = row["session"], row["contract"]
        if c is None:
            continue
        lo = pd.Timestamp(f"{(pd.Timestamp(s) - pd.Timedelta(days=1)).date()} 18:00", tz=se.ET).tz_convert("UTC").value
        hi = pd.Timestamp(f"{s} 17:00", tz=se.ET).tz_convert("UTC").value
        f = data[c][(data[c].session_end_date.astype(str) == s) & (data[c].window_start >= lo) & (data[c].window_start < hi)]
        parts.append(pd.DataFrame({"ts_ns": f.window_start.astype("int64").values, "session": s, "contract": c, "open": f.open.values,
                                   "high": f.high.values, "low": f.low.values, "close": f.close.values, "volume": f.volume.values}))
        table.append({"session": s, "roll_event": bool(row["roll_event"])})
    frame = pd.concat(parts, ignore_index=True)
    return se.Market(frame, pd.DataFrame(table)), {t["session"] for t in table if not t["roll_event"]}, events.digest(frame.ts_ns.tolist()[-50:])


def forecast():
    rec = require_frozen()
    freeze_, coef, extra = frozen_inputs()
    m, ok, snap = market()
    s = datetime.now(timezone.utc).astimezone(pd.Timestamp(0, tz=se.ET).tz).date().isoformat()
    if s not in m.data:
        raise SystemExit(f"⚠️ No forward data for session {s}; run collect first")
    covered = [x for x in m.order if x < s and ff.horizon_stats(m, x) is not None]
    if len(covered) < 20:
        raise SystemExit(f"⏳ {len(covered)} forward sessions with full horizons; 20 needed before the first forecast")
    row, why = ff.build_row(m, s, set(f1_spec.ANNOUNCEMENT_DAYS), covered)
    if row is None:
        raise SystemExit(f"⚠️ No forecast for {s}: {why}")
    verdict = next((r["outcome"]["verdict"] for r in registry.read_registry() if r["event_type"] == "experiment_outcome" and r.get("strategy_id") == f1_spec.TRIAL_DIRECTION), "PENDING")
    f = fj.make_forecast(m, s, row, coef, freeze_, verdict, rec["mag_resid_sd"], rec["dev_atr_ratio_median"], snap)
    print(json.dumps(fj.append_forecast(f)["strategist_note"]))


def score():
    require_frozen()
    m, _, _ = market()
    rows = fj.read()
    done = {r["forecast_event_id"] for r in rows if r["kind"] == "OUTCOME"}
    now = datetime.now(timezone.utc)
    for f in [r for r in rows if r["kind"] == "FORECAST" and r["event_id"] not in done]:
        if now.timestamp() * 1e9 >= se.at(f["session"], "13:30", se.ET) and f["session"] in m.data:
            print(fj.append_outcome(m, f)["status"], f["session"])


def status():
    rows = fj.read()
    print(json.dumps({"forecasts": sum(r["kind"] == "FORECAST" for r in rows), "outcomes": sum(r["kind"] == "OUTCOME" for r in rows),
                      "scorecard": fj.scorecard(rows)}, indent=1, default=float))


if __name__ == "__main__":
    {"freeze": freeze, "collect": collect, "forecast": forecast, "score": score, "status": status}[sys.argv[1]]()
