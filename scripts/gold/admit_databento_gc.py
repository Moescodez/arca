#!/usr/bin/env python3
"""GOLD-GC-HIST-ADMISSION-v1: structural admission of Databento GC bars (GOLD-GC-HIST-PARTITION-PLAN-v1).

The same safeguards as GOLD-MGC-HIST-ADMISSION-v2, applied to GC: structural bar checks (as quality.validate_bars, without
its MGC-only symbol pattern), front contract by roll rule v2 (contracts.select_front, first notice days from Databento
definitions, rule-based business holidays), full sessions 18:00 ET prior day to before 17:00 ET, minutes never filled,
holiday exclusions from hist_calendar's rule, deterministic snapshot bytes. No signal, statistic or outcome is computed.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import pandas as pd  # noqa: E402

import admit_databento_mgc as am  # noqa: E402  (session_of only; not edited)
from src.backtest.gold import contracts as gc, gc_hist as gh, hist_calendar as hc, hist_specs as hs, registry_events as events  # noqa: E402

ET = "America/New_York"
DATA = ROOT / "data/futures/gold_gc_hist_v1"
EVID = ROOT / "reports/futures/claude_research/gold_gc_hist_v1"
NAME = "GOLD-GC-HIST-ADMISSION-v1"
GC_OUTRIGHT = re.compile(r"^GC([FGHJKMNQUVXZ])(\d)$")
TICK = 0.1
NS_MIN = 60_000_000_000


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def validate(f: pd.DataFrame, ticker: str) -> list[str]:
    """quality.validate_bars' checks for one GC contract."""
    errs = []
    ts = pd.to_datetime(f.window_start, unit="ns", utc=True)
    if not ts.is_monotonic_increasing or ts.duplicated().any():
        errs.append("unordered_or_duplicate_timestamps")
    if (ts.dt.second != 0).any():
        errs.append("non_minute_timestamp")
    px = f[["open", "high", "low", "close"]].astype(float)
    if (px <= 0).any().any() or (f.volume.astype(float) < 0).any():
        errs.append("nonpositive_price_or_negative_volume")
    if ((f.high < px.max(axis=1)) | (f.low > px.min(axis=1))).any():
        errs.append("invalid_ohlc_geometry")
    t = px / TICK
    if ((t - t.round()).abs() > 1e-6).any().any():
        errs.append("off_tick_price")
    if set(f.ticker) != {ticker}:
        errs.append("mixed_or_wrong_contract")
    return errs


def main() -> int:
    events.require("research_decision", gh.PROPOSAL)
    events.require("research_decision", gh.NAME)
    a, b = gh.PARTITIONS["warm_up"][0], gh.PARTITIONS["validation"][1]
    frames = []
    for f in sorted((DATA / "raw").glob("ohlcv-1m_*.csv")):
        d = pd.read_csv(f, usecols=["ts_event", "rtype", "open", "high", "low", "close", "volume", "symbol"])
        frames.append(d[d.rtype == 33])
    d = pd.concat(frames, ignore_index=True)
    d["window_start"] = pd.to_datetime(d.ts_event, utc=True).astype("int64")
    d["session_end_date"] = am.session_of(d.window_start)
    d["ticker"] = d.symbol.astype(str)
    bars = {t: g.drop_duplicates("window_start").sort_values("window_start").reset_index(drop=True) for t, g in d.groupby("ticker") if GC_OUTRIGHT.fullmatch(t)}
    failed = {t: e for t, f in bars.items() if (e := validate(f, t))}
    if failed:
        raise SystemExit(f"⚠️ GC bar validation failed: {failed}")
    holidays = hc.business_holidays(str(int(a[:4]) - 1) + "-01-01", str(int(b[:4]) + 1) + "-12-31")
    defs = pd.concat([pd.read_csv(f, usecols=["raw_symbol", "expiration", "instrument_class"]) for f in sorted((DATA / "raw").glob("definition_*.csv"))])
    defs = defs[defs.raw_symbol.isin(bars) & (defs.instrument_class == "F")].drop_duplicates("raw_symbol")
    cons = []
    for r in defs.itertuples():
        exp, month = pd.Timestamp(r.expiration).date(), gc.MONTH_CODES[r.raw_symbol[2]]
        if exp.month != month:
            raise SystemExit(f"⚠️ {r.raw_symbol} expires {exp}, not in its delivery month")
        if r.raw_symbol[2] in hs.LIQUID_MONTHS:
            cons.append(gc.Contract(r.raw_symbol, exp.year, month, gc.first_notice_day(exp.year, month, holidays), exp))
    cons.sort(key=lambda c: (c.year, c.month))
    rule = hc.excluded_sessions(a, b)
    volume = {(s, t): float(v) for t, f in bars.items() for s, v in f.groupby("session_end_date").volume.sum().items()}
    sessions_all = sorted({s for f in bars.values() for s in f.session_end_date if a <= s <= b and pd.Timestamp(s).dayofweek < 5})
    parts, rows = [], []
    for fr in gc.select_front(sessions_all, volume, cons, holidays):
        s, c = fr["session"], fr["contract"]
        if c is None:
            continue
        lo = pd.Timestamp(f"{(pd.Timestamp(s) - pd.Timedelta(days=1)).date()} 18:00", tz=ET).tz_convert("UTC").value
        hi = pd.Timestamp(f"{s} 17:00", tz=ET).tz_convert("UTC").value
        f = bars[c]
        f = f[(f.session_end_date == s) & (f.window_start >= lo) & (f.window_start < hi)]
        if f.empty:
            continue
        gaps = f.window_start.diff().dropna() // NS_MIN - 1
        reason = rule.get(s)
        rows.append({"session": s, "partition": hs.partition_of(s), "contract": c, "minutes": int(len(f)), "possible_minutes": int((hi - lo) // NS_MIN),
                     "longest_gap_minutes": int(gaps.max()) if len(gaps) else 0, "roll_event": bool(fr["roll_event"]), "roll_reason": fr["reason"],
                     "calendar_reason": f"holiday_rule:{reason}" if reason else "rule_ok", "early_close": bool(reason)})
        parts.append(pd.DataFrame({"ts_ns": f.window_start.values, "session": s, "contract": c, "open": f.open.values, "high": f.high.values,
                                   "low": f.low.values, "close": f.close.values, "volume": f.volume.values}))
    series = pd.concat(parts, ignore_index=True)
    if not series.ts_ns.is_monotonic_increasing or series.ts_ns.duplicated().any():
        raise SystemExit("⚠️ GC front series is not strictly ordered")
    snap = DATA / "normalized" / "GC_front_full_session_history_v1.csv.gz"
    snap.parent.mkdir(parents=True, exist_ok=True)
    series.to_csv(snap, index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.10g")
    table = pd.DataFrame(rows)
    EVID.mkdir(parents=True, exist_ok=True)
    table.to_csv(EVID / "admission_sessions_history_v1.csv", index=False)
    report = {"name": f"{NAME}-history", "instrument": "GC", "plan": gh.NAME, "snapshot": str(snap.relative_to(ROOT)), "snapshot_sha256": sha(snap),
              "rows": int(len(series)), "sessions": int(len(table)), "contracts": [c.ticker for c in cons], "roll_sessions": int(table.roll_event.sum()),
              "rule_excluded_sessions": int(table.early_close.sum()), "median_minutes": float(table.minutes.median()),
              "sessions_with_gap_over_5": int((table.longest_gap_minutes > 5).sum())}
    (EVID / "admission_history_v1.json").write_text(json.dumps(report, indent=2) + "\n")
    events.record("dataset_admission", report["name"], {k: report[k] for k in ("instrument", "plan", "snapshot", "snapshot_sha256", "rows", "sessions",
                                                                              "roll_sessions", "rule_excluded_sessions")}, source="scripts/gold/admit_databento_gc.py")
    print(json.dumps({k: report[k] for k in ("rows", "sessions", "roll_sessions", "rule_excluded_sessions", "median_minutes", "sessions_with_gap_over_5")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
