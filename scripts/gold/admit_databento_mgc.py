#!/usr/bin/env python3
"""GOLD-MGC-HIST-ADMISSION-v2: structural admission of Databento MGC bars (GOLD-MGC-HIST-PARTITION-PLAN-v1).

Structure only: bar validation (quality.validate_bars), front contract by roll rule v2 (contracts.select_front with
first notice days from Databento definitions and rule-based business holidays), full sessions 18:00 ET prior day to before
17:00 ET, minutes never filled. Calendar exclusions come from hist_calendar's rule, known in advance. No signal, statistic
or outcome is computed. Sessions with an early bar end or a long midday halt that the rule does not exclude are listed as
calendar candidates for checking against CME's published notices (timestamps only).

    .venv/bin/python scripts/gold/admit_databento_mgc.py reconciliation   # 2025 window: also compared with Massive v3
    .venv/bin/python scripts/gold/admit_databento_mgc.py history          # 2018-07-02..2024-10-31, after the spec is registered
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.gold import contracts as gc, hist_calendar as hc, hist_specs as hs, quality, registry_events as events  # noqa: E402

ET = "America/New_York"
DATA = ROOT / "data/futures/gold_mgc_hist_v1"
EVID = ROOT / "reports/futures/claude_research/gold_mgc_hist_v1"
NAME = "GOLD-MGC-HIST-ADMISSION-v2"   # v2: deterministic snapshot bytes (gzip mtime fixed); v1 hashes varied run to run
NS_MIN = 60_000_000_000


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def session_of(ts_ns: pd.Series) -> pd.Series:
    """COMEX session date: a minute at ET time t belongs to the session ending on the ET date of t + 6 hours."""
    et = pd.to_datetime(ts_ns, utc=True).dt.tz_convert(ET)
    return (et + pd.Timedelta(hours=6)).dt.strftime("%Y-%m-%d")


def load_bars(purpose: str) -> dict[str, pd.DataFrame]:
    files = sorted((DATA / "raw" / purpose).glob("ohlcv-1m_*.csv"))
    if not files:
        raise SystemExit(f"⚠️ No {purpose} bars on disk")
    frames = []
    for f in files:
        d = pd.read_csv(f, usecols=["ts_event", "rtype", "open", "high", "low", "close", "volume", "symbol"])
        frames.append(d[d.rtype == 33])
    d = pd.concat(frames, ignore_index=True)
    d["window_start"] = pd.to_datetime(d.ts_event, utc=True).astype("int64")
    d["session_end_date"] = session_of(d.window_start)
    d["ticker"] = d.symbol.astype(str)
    out = {}
    for t, g in d.groupby("ticker"):
        if gc.OUTRIGHT.fullmatch(t):
            out[t] = g.drop_duplicates("window_start").sort_values("window_start").reset_index(drop=True)
    return out


def load_contracts(purpose: str, tickers, holidays) -> list[gc.Contract]:
    defs = pd.concat([pd.read_csv(f, usecols=["raw_symbol", "expiration", "instrument_class"]) for f in sorted((DATA / "raw" / purpose).glob("definition_*.csv"))])
    defs = defs[defs.raw_symbol.isin(tickers) & (defs.instrument_class == "F")].drop_duplicates("raw_symbol")
    out = []
    for r in defs.itertuples():
        exp = pd.Timestamp(r.expiration).date()
        month = gc.MONTH_CODES[r.raw_symbol[3]]
        if exp.month != month:   # MGC expires in its delivery month; anything else means a misread definition
            raise SystemExit(f"⚠️ {r.raw_symbol} expires {exp}, not in its delivery month")
        year = exp.year
        if r.raw_symbol[3] in hs.LIQUID_MONTHS:
            out.append(gc.Contract(r.raw_symbol, year, month, gc.first_notice_day(year, month, holidays), exp))
    return sorted(out, key=lambda c: (c.year, c.month))


def admit(purpose: str) -> dict:
    events.require("research_decision", hs.NAME)
    a, b = (hs.PARTITIONS["reconciliation"] if purpose == "reconciliation" else (hs.PARTITIONS["warm_up"][0], hs.PARTITIONS["validation"][1]))
    bars = load_bars(purpose)
    validation = {t: quality.validate_bars(f, t) for t, f in bars.items()}
    failed = {t: v["errors"] for t, v in validation.items() if not v["admitted"]}
    if failed:
        raise SystemExit(f"⚠️ bar validation failed: {failed}")
    holidays = hc.business_holidays(str(int(a[:4]) - 1) + "-01-01", str(int(b[:4]) + 1) + "-12-31")
    cons = load_contracts(purpose, set(bars), holidays)
    rule = hc.excluded_sessions(a, b)
    volume = {(s, t): float(v) for t, f in bars.items() for s, v in f.groupby("session_end_date").volume.sum().items()}
    sessions_all = sorted({s for f in bars.values() for s in f.session_end_date if a <= s <= b and pd.Timestamp(s).dayofweek < 5})
    fronts = gc.select_front(sessions_all, volume, cons, holidays)
    parts, rows, candidates = [], [], []
    for fr in fronts:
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
        et = pd.to_datetime(f.window_start, utc=True).dt.tz_convert(ET)
        last_et = et.iloc[-1].strftime("%H:%M")
        day = f[et.dt.strftime("%Y-%m-%d") == s]
        mid = day.window_start.diff().dropna() // NS_MIN - 1 if len(day) else pd.Series(dtype=float)
        reason = rule.get(s)
        row = {"session": s, "partition": hs.partition_of(s), "contract": c, "minutes": int(len(f)), "possible_minutes": int((hi - lo) // NS_MIN),
               "longest_gap_minutes": int(gaps.max()) if len(gaps) else 0, "roll_event": bool(fr["roll_event"]), "roll_reason": fr["reason"],
               "calendar_reason": f"holiday_rule:{reason}" if reason else "rule_ok", "early_close": bool(reason), "last_bar_et": last_et}
        rows.append(row)
        if not reason and (last_et < "16:00" or (len(mid) and int(mid.max()) > 60)):
            candidates.append({"session": s, "last_bar_et": last_et, "longest_same_day_gap_minutes": int(mid.max()) if len(mid) else None})
        parts.append(pd.DataFrame({"ts_ns": f.window_start.values, "session": s, "contract": c, "open": f.open.values, "high": f.high.values,
                                   "low": f.low.values, "close": f.close.values, "volume": f.volume.values}))
    series = pd.concat(parts, ignore_index=True)
    if not series.ts_ns.is_monotonic_increasing or series.ts_ns.duplicated().any():
        raise SystemExit("⚠️ front series is not strictly ordered")
    snap = DATA / "normalized" / f"MGC_front_full_session_{purpose}_v2.csv.gz"
    snap.parent.mkdir(parents=True, exist_ok=True)
    series.to_csv(snap, index=False, compression={"method": "gzip", "mtime": 0}, float_format="%.10g")
    table = pd.DataFrame(rows)
    EVID.mkdir(parents=True, exist_ok=True)
    table.to_csv(EVID / f"admission_sessions_{purpose}_v2.csv", index=False)
    report = {"name": f"{NAME}-{purpose}", "instrument": "MGC", "plan": hs.NAME, "snapshot": str(snap.relative_to(ROOT)), "snapshot_sha256": sha(snap),
              "rows": int(len(series)), "sessions": int(len(table)), "contracts": [c.ticker for c in cons],
              "first_notice_days": {c.ticker: c.first_notice.isoformat() for c in cons}, "roll_sessions": int(table.roll_event.sum()),
              "rule_excluded_sessions": int(table.early_close.sum()), "calendar_candidates": candidates,
              "median_minutes": float(table.minutes.median()), "sessions_with_gap_over_5": int((table.longest_gap_minutes > 5).sum()),
              "bar_validation": {t: {k: v[k] for k in ("admitted", "rows")} for t, v in validation.items()},
              "limits": ["Structure only; no signal or outcome", "Calendar candidates are checked against CME notices before any run"]}
    (EVID / f"admission_{purpose}_v2.json").write_text(json.dumps(report, indent=2) + "\n")
    events.record("dataset_admission", report["name"], {k: report[k] for k in ("instrument", "plan", "snapshot", "snapshot_sha256", "rows", "sessions",
                                                                              "roll_sessions", "rule_excluded_sessions")}, source="scripts/gold/admit_databento_mgc.py")
    return report


def compare_with_massive(report: dict) -> dict:
    """Reconciliation window only: front contract and minutes per session against Massive admission v3."""
    mine = pd.read_csv(EVID / "admission_sessions_reconciliation_v2.csv").set_index("session")
    v3 = pd.read_csv(ROOT / "reports/futures/claude_research/gold_mgc_v1/admission_sessions_v3.csv").set_index("session")
    both = mine.index.intersection(v3.index)
    out = {"sessions_databento": int(len(mine)), "sessions_massive": int(len(v3.loc[v3.index.isin(mine.index) | ((v3.index >= hs.PARTITIONS["reconciliation"][0]) & (v3.index <= hs.PARTITIONS["reconciliation"][1]))])),
           "matched_sessions": int(len(both)),
           "same_front_contract": int((mine.loc[both, "contract"] == v3.loc[both, "contract"]).sum()),
           "same_roll_flag": int((mine.loc[both, "roll_event"].astype(bool) == v3.loc[both, "roll_event"].astype(bool)).sum()),
           "same_minutes": int((mine.loc[both, "minutes"] == v3.loc[both, "minutes"]).sum()),
           "differences": [{"session": s, "databento": [mine.loc[s, "contract"], int(mine.loc[s, "minutes"]), bool(mine.loc[s, "roll_event"])],
                            "massive": [v3.loc[s, "contract"], int(v3.loc[s, "minutes"]), bool(v3.loc[s, "roll_event"])]}
                           for s in both if (mine.loc[s, "contract"], int(mine.loc[s, "minutes"]), bool(mine.loc[s, "roll_event"])) !=
                           (v3.loc[s, "contract"], int(v3.loc[s, "minutes"]), bool(v3.loc[s, "roll_event"]))][:20]}
    (EVID / "admission_reconciliation_vs_massive_v2.json").write_text(json.dumps(out, indent=2) + "\n")
    return out


def main() -> int:
    purpose = sys.argv[1] if len(sys.argv) > 1 else ""
    if purpose not in ("reconciliation", "history"):
        raise SystemExit("usage: admit_databento_mgc.py reconciliation|history")
    rep = admit(purpose)
    print(json.dumps({k: rep[k] for k in ("rows", "sessions", "roll_sessions", "rule_excluded_sessions", "median_minutes", "sessions_with_gap_over_5")}, indent=1))
    print("calendar candidates:", rep["calendar_candidates"][:20])
    if purpose == "reconciliation":
        print(json.dumps(compare_with_massive(rep), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
