"""Admit downloaded MGC warm-up and development bars. Structure only; no strategy outcome is computed.

Steps: validate each contract, choose the front contract per session from prior-session
volume, keep the 09:30-15:59 ET window of sessions where the calendar shows it fully open
and all 390 minutes exist (never filled), exclude roll sessions from evaluation, write one
hashed snapshot and register the admission.

    .venv/bin/python scripts/gold/admit_mgc.py
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.gold import contracts as gc, quality, registry_events as events, sessions, specs  # noqa: E402

DATA = ROOT / "data/futures/gold_mgc_v1"
OUT = ROOT / "reports/futures/claude_research/gold_mgc_v1"
ACQ = "GOLD-MGC-ACQUISITION-WARMUP-DEV-v1"
NAME = "GOLD-MGC-ADMISSION-WARMUP-DEV-v2"
SUPERSEDES = "GOLD-MGC-ADMISSION-WARMUP-DEV-v1"
ROLL_RULE = "GOLD-MGC-ROLL-RULE-v2"
PERMITTED = ("warmup", "development")


def read_gz(path):
    with gzip.open(path, "rt", encoding="utf-8") as h:
        return json.load(h)


def main() -> int:
    events.require("research_decision", ROLL_RULE)
    reg = events.require("dataset_acquisition_registration", ACQ)["payload"]
    receipt = events.require("dataset_acquisition_receipt", ACQ + "-RECEIPT")["payload"]
    schedule = read_gz(DATA / "metadata/schedules.json.gz")
    if events.digest(schedule) != reg["schedule_sha256"]:
        raise RuntimeError("schedule file differs from the registered acquisition")
    cal = sessions.session_table(schedule)
    start, end = reg["session_range"]
    cal = cal[(cal.session >= start) & (cal.session <= end) & cal.open_utc.notna()].reset_index(drop=True)
    holidays = [date.fromisoformat(h) for h in reg["holidays_from_calendar"]]

    frames, validation = {}, {}
    for r in receipt["receipts"]:
        folder = DATA / "raw" / r["ticker"]
        for name, digest in r["raw_sha256"].items():
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError(f"{r['ticker']}/{name} hash differs from its receipt")
        rows = [row for p in sorted(folder.glob("page_*.json.gz")) for row in (read_gz(p).get("results") or [])]
        frame = pd.DataFrame(rows).sort_values("window_start", kind="stable").reset_index(drop=True) if rows else pd.DataFrame()
        validation[r["ticker"]] = quality.validate_bars(frame, r["ticker"])
        if not frame.empty:
            if not set(frame.session_end_date.astype(str)).issubset({s for s in frame.session_end_date.astype(str) if specs.partition_of(s) in PERMITTED}):
                raise specs.SealedPartitionError(f"{r['ticker']} holds sessions outside warm-up and development")
            frames[r["ticker"]] = frame
    failed = {t: v["errors"] for t, v in validation.items() if not v["admitted"]}

    contracts = [gc.Contract(q["ticker"], *gc.parse_outright(q["ticker"], int(q["first_notice"][:4])),
                             date.fromisoformat(q["first_notice"])) for q in reg["requests"]
                 if q["ticker"][3] in specs.LIQUID_MONTHS]
    volume = {}
    coverage = {}
    for t, f in frames.items():
        cov = quality.session_coverage(f)
        coverage[t] = cov.set_index("session")
        for s, v in zip(cov.session, cov.volume):
            volume[(s, t)] = float(v)
    floor = reg["calendar_floor"]
    pre_floor = sorted({s for f in frames.values() for s in f.session_end_date.astype(str) if s < floor and specs.partition_of(s) in PERMITTED})
    session_list = pre_floor + cal.session.tolist()
    calendar = cal.set_index("session")
    fronts = pd.DataFrame(gc.select_front(session_list, volume, contracts, holidays))

    kept, per_session = [], []
    for row in fronts.itertuples():
        part = specs.partition_of(row.session)
        if row.session in calendar.index:
            c = calendar.loc[row.session]
            window_open, cal_reason, early = bool(c.window_eligible), c.reason, bool(c.early_close)
        else:
            window_open, cal_reason, early = None, "calendar_unavailable", None
        info = {"session": row.session, "partition": part, "contract": row.contract, "roll_event": bool(row.roll_event),
                "roll_reason": row.reason, "calendar_window_open": window_open, "calendar_reason": cal_reason, "early_close": early}
        cov = coverage.get(row.contract)
        n = int(cov.loc[row.session, "window_minutes"]) if cov is not None and row.session in cov.index else 0
        info["window_minutes"] = n
        info["admitted"] = bool(window_open is not False and n == sessions.WINDOW_MINUTES and row.contract is not None and row.contract not in failed)
        info["evaluation_eligible"] = bool(info["admitted"] and part == "development" and not row.roll_event)
        per_session.append(info)
        if info["admitted"]:
            f = frames[row.contract]
            f = f[f.session_end_date.astype(str) == row.session]
            utc = pd.to_datetime(f.window_start, unit="ns", utc=True)
            et = utc.dt.tz_convert(sessions.ET)
            minute = et.dt.hour * 60 + et.dt.minute
            f = f[(minute >= sessions.WINDOW_FIRST_MINUTE) & (minute <= sessions.WINDOW_LAST_MINUTE) & (et.dt.strftime("%Y-%m-%d") == row.session)]
            utc = pd.to_datetime(f.window_start, unit="ns", utc=True)
            kept.append(pd.DataFrame({"open": f.open.values, "high": f.high.values, "low": f.low.values, "close": f.close.values,
                                      "volume": f.volume.values, "session_end_date": row.session, "selected_contract": row.contract,
                                      "roll_event": bool(row.roll_event), "bar_start_utc": utc.dt.strftime("%Y-%m-%dT%H:%M:%SZ").values,
                                      "bar_start_et": utc.dt.tz_convert(sessions.ET).dt.strftime("%Y-%m-%dT%H:%M:%S%z").values,
                                      "instrument": "MGC"}))
    series = pd.concat(kept, ignore_index=True)
    snap = DATA / "normalized/MGC_window_0930_1559_front_warmup_dev_v2.csv.gz"
    snap.parent.mkdir(parents=True, exist_ok=True)
    series.to_csv(snap, index=False, compression="gzip", float_format="%.10g")
    snap_sha = hashlib.sha256(snap.read_bytes()).hexdigest()

    ps = pd.DataFrame(per_session)
    # Structural sizing check on WARM-UP only (never evaluated): 15-minute bar ranges in USD per contract.
    warm = series[series.session_end_date.map(specs.partition_of) == "warmup"].copy()
    warm["slot"] = warm.session_end_date + (pd.to_datetime(warm.bar_start_utc).dt.tz_convert(sessions.ET).dt.hour * 60
                                            + pd.to_datetime(warm.bar_start_utc).dt.tz_convert(sessions.ET).dt.minute - 570).floordiv(15).astype(str)
    rng = warm.groupby("slot").agg(h=("high", "max"), l=("low", "min"))
    usd = (rng.h - rng.l) * specs.PRODUCT["point"]
    dev = ps[ps.partition == "development"]
    report = {"name": NAME, "supersedes": SUPERSEDES, "roll_rule": ROLL_RULE, "instrument": "MGC", "acquisition": ACQ, "plan_sha256": specs.plan_sha256(),
              "snapshot": str(snap.relative_to(ROOT)), "snapshot_sha256": snap_sha, "rows": int(len(series)),
              "contracts": {t: {k: v for k, v in validation[t].items() if k != "errors"} | {"errors": validation[t]["errors"]} for t in validation},
              "contracts_failed": failed,
              "calendar_sessions": {p: int((ps.partition == p).sum()) for p in PERMITTED},
              "admitted_sessions": {p: int((ps.admitted & (ps.partition == p)).sum()) for p in PERMITTED},
              "development_evaluation_sessions": int(dev.evaluation_eligible.sum()),
              "calendar_floor": floor,
              "calendar_unavailable_sessions": {p: int(((ps.calendar_reason == "calendar_unavailable") & (ps.partition == p)).sum()) for p in PERMITTED},
              "excluded_development": {"calendar_window_not_open": dev[dev.calendar_window_open == False].session.tolist(),  # noqa: E712
                                       "incomplete_390": dev[(dev.calendar_window_open != False) & (dev.window_minutes != 390)][["session", "window_minutes"]].values.tolist(),  # noqa: E712
                                       "roll_sessions": dev[dev.roll_event].session.tolist()},
              "rolls": ps[ps.roll_event | (ps.roll_reason == "start")][["session", "contract", "roll_reason"]].values.tolist(),
              "warmup_15m_range_usd_per_contract": {"bars": int(len(usd)), "median": float(usd.median()), "p90": float(usd.quantile(.9)),
                                                    "share_under_250": float((usd < 250).mean())},
              "limits": ["Structure only. No strategy was run", "Validation and sealed holdout were not downloaded",
                         "Roll by prior-session volume within the 09:30-15:59 ET window contract's full session volume"]}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "admission_v2.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    ps.to_csv(OUT / "admission_sessions_v2.csv", index=False)
    events.record("dataset_admission", NAME, {k: report[k] for k in ("supersedes", "roll_rule", "instrument", "acquisition", "plan_sha256", "snapshot", "snapshot_sha256",
                                                                     "rows", "admitted_sessions", "development_evaluation_sessions", "contracts_failed")},
                  source="scripts/gold/admit_mgc.py")
    print(json.dumps({k: report[k] for k in ("rows", "calendar_sessions", "admitted_sessions", "development_evaluation_sessions",
                                             "contracts_failed", "warmup_15m_range_usd_per_contract")}, indent=1))
    print("excluded:", {k: len(v) for k, v in report["excluded_development"].items()})
    print("rolls:", report["rolls"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
