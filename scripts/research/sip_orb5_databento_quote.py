"""SIP-ORB5-LONG-v1 stage 0: free Databento metadata quotes (owner-approved 2026-12-10). Nothing is downloaded or bought.

    .venv/bin/python scripts/research/sip_orb5_databento_quote.py

Approval (owner, 2026-12-10): "Run free Databento metadata checks (get_dataset_condition and get_cost only, zero
download/purchase) for the two full windows (2018-05..2022-10 and 2024-11..2026-01) for first-5-min bars, AND a tiny
20-session slippage-census quote (tbbo/mbp-1 or 1m+spread around 09:30-10:00 ET on eligible high-RVOL days)."

Calls only metadata.get_dataset_condition and metadata.get_cost. Both are free and return metadata; neither delivers data.

1. Condition of each candidate dataset over W1 (2018-05-01..2022-10-31) and W2 (2024-11-01..2026-01-02).
2. First-5-minute bars (ohlcv-1m, ALL_SYMBOLS, 09:30-09:35 ET): get_cost for 12 evenly spaced sessions per window and
   dataset, extrapolated to every session; plus the whole-window, whole-day cost as an upper bound.
3. Slippage census: 20 evenly spaced 2025 sessions of W2, the 10 eligible common stocks per session with the highest
   daily volume ratio (volume_t / mean volume t-14..t-1, from the held daily snapshot through sip_orb5_census.load()),
   09:30-10:00 ET, schemas tbbo, mbp-1, bbo-1m and ohlcv-1m. The volume ratio uses the full day's volume, so it is a
   proxy picked only to price a quote, not a rule; a real census would pick by first-5-minute RVOL. The picks
   (2025 tickers) go to a gitignored file under data/ and are never printed.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

import sip_orb5_census as CEN  # noqa: E402
import tlt_monthend_calendar_check as CAL  # noqa: E402
from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import assert_permitted  # noqa: E402

ET = ZoneInfo("America/New_York")
FREE = ("metadata.get_cost", "metadata.get_dataset_condition")
W = {"W1": (date(2018, 5, 1), date(2022, 10, 31)), "W2": (date(2024, 11, 1), date(2026, 1, 2))}
COND_DATASETS = ("XNAS.ITCH", "XNYS.PILLAR", "XNAS.BASIC", "EQUS.MINI", "DBEQ.BASIC", "EQUS.SUMMARY")
BAR_DATASETS = {"W1": ("XNAS.ITCH", "XNYS.PILLAR"),            # XNAS.BASIC starts 2024-07-01 (first quote run)
                "W2": ("EQUS.MINI", "XNAS.ITCH", "XNYS.PILLAR")}
SLIP_DATASETS = ("EQUS.MINI", "XNAS.ITCH")
SLIP_SCHEMAS = ("tbbo", "mbp-1", "bbo-1m", "ohlcv-1m")
N_SAMPLE, N_SLIP_SESSIONS, N_NAMES = 12, 20, 10
OUT = ROOT / "reports/research/sip_orb5_long_v1/census/DATABENTO_QUOTE.json"
PICKS = ROOT / "data/research/sip_orb5_long_v1/slippage_quote_picks_2025.json"


def is_session(d: date) -> bool:
    return d.weekday() < 5 and not CAL.is_holiday(d.year, d.month, d.day) and d.isoformat() not in CAL.UNSCHEDULED


def sessions_between(a: date, b: date) -> list[date]:
    out, d = [], a
    while d <= b:
        if is_session(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def utc(d: date, hh: int, mm: int) -> str:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def meta(k: str, endpoint: str, params: dict):
    assert endpoint in FREE
    for attempt in range(6):
        try:
            if endpoint == "metadata.get_cost":              # POST takes up to 2,000 symbols
                r = requests.post(f"{BASE}/{endpoint}", auth=(k, ""), data=params, timeout=120)
            else:                                             # get_dataset_condition is GET only
                r = requests.get(f"{BASE}/{endpoint}", auth=(k, ""), params=params, timeout=120)
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        if r.status_code != 200:
            return {"error": r.status_code, "detail": r.text[:300]}
        return r.json()
    return {"error": "repeated failures"}


def spread(xs: list, n: int) -> list:
    if len(xs) <= n:
        return list(xs)
    return [xs[round(i * (len(xs) - 1) / (n - 1))] for i in range(n)]


def condition_summary(c) -> dict:
    if not isinstance(c, list):
        return c
    out: dict = {}
    for row in c:
        out[row.get("condition")] = out.get(row.get("condition"), 0) + 1
    bad = [row["date"] for row in c if row.get("condition") != "available"]
    return {"days_by_condition": out, "first": c[0]["date"] if c else None, "last": c[-1]["date"] if c else None,
            "not_available_dates": bad[:40]}


def main() -> None:
    for a, b in W.values():                                     # every symbol in ALL_SYMBOLS, index trackers included
        for inst in ("SPY", "QQQ", "IWM", "AAPL"):
            assert_permitted(inst, a, b)
    k = key()
    out: dict = {"study": "SIP-ORB5-LONG-v1", "stage": "0 Databento quote", "endpoints": list(FREE), "delivered": False,
                 "purchased": False, "windows": {w: [a.isoformat(), b.isoformat()] for w, (a, b) in W.items()}}

    out["condition"] = {}
    for w, (a, b) in W.items():
        for ds in COND_DATASETS:
            c = meta(k, "metadata.get_dataset_condition",
                     {"dataset": ds, "start_date": a.isoformat(), "end_date": b.isoformat()})
            out["condition"][f"{w} {ds}"] = condition_summary(c)

    out["first5_ohlcv1m_all_symbols"] = {}
    for w, (a, b) in W.items():
        sess = sessions_between(a, b)
        sample = spread(sess, N_SAMPLE)
        for ds in BAR_DATASETS[w]:
            row: dict = {"sessions": len(sess), "sample_sessions": len(sample)}
            costs = []
            for s in sample:
                c = meta(k, "metadata.get_cost", {"dataset": ds, "symbols": "ALL_SYMBOLS", "schema": "ohlcv-1m",
                                                  "start": utc(s, 9, 30), "end": utc(s, 9, 35)})
                if isinstance(c, dict):
                    row.setdefault("errors", []).append(c)
                else:
                    costs.append(float(c))
            if costs:
                row.update(sample_cost_usd_mean=round(sum(costs) / len(costs), 6),
                           sample_cost_usd_max=round(max(costs), 6),
                           extrapolated_window_usd=round(sum(costs) / len(costs) * len(sess), 2))
            full = meta(k, "metadata.get_cost", {"dataset": ds, "symbols": "ALL_SYMBOLS", "schema": "ohlcv-1m",
                                                 "start": a.isoformat(), "end": (b + timedelta(days=1)).isoformat()})
            row["whole_window_all_minutes_usd"] = full if isinstance(full, dict) else round(float(full), 2)
            out["first5_ohlcv1m_all_symbols"][f"{w} {ds}"] = row

    # slippage-census quote: 20 sessions of 2025, top 10 by the daily volume-ratio proxy
    d = CEN.load()
    sessions = d["sessions"]
    idx = [i for i in range(CEN.LOOKBACK + 1, len(sessions)) if sessions[i].year == 2025]
    picks = []
    for i in spread(idx, N_SLIP_SESSIONS):
        ranked = sorted(((d["bars"][t][i][4] / v, t) for t, _o, v, _a in CEN.eligible(d, i)), reverse=True)
        picks.append({"session": sessions[i].isoformat(), "symbols": [t for _r, t in ranked[:N_NAMES]]})
    PICKS.parent.mkdir(parents=True, exist_ok=True)
    PICKS.write_text(json.dumps(picks, indent=1))
    out["slippage_quote"] = {"sessions": len(picks), "names_per_session": N_NAMES, "window_et": "09:30-10:00",
                             "pick_rule": "top 10 eligible by volume_t / mean volume t-14..t-1 (proxy; full-day volume)",
                             "rows": {}}
    for ds in SLIP_DATASETS:
        for sch in SLIP_SCHEMAS:
            tot, errs = 0.0, []
            for p in picks:
                s = date.fromisoformat(p["session"])
                c = meta(k, "metadata.get_cost", {"dataset": ds, "symbols": ",".join(p["symbols"]), "schema": sch,
                                                  "stype_in": "raw_symbol", "start": utc(s, 9, 30), "end": utc(s, 10, 0)})
                if isinstance(c, dict):
                    errs.append(c)
                else:
                    tot += float(c)
            out["slippage_quote"]["rows"][f"{ds} {sch}"] = {"total_usd": round(tot, 4), "errors": len(errs),
                                                           "first_error": errs[0] if errs else None}
    out["quoted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
