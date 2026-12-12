"""TLT-MONTHEND-FLOW-v1: Python mirror of the Pine tdLeft calendar, checked without price data.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/tlt_monthend_calendar_check.py

The functions below translate pinescript/TLT_MONTHEND_FLOW_v1.pine line for line (same integer arithmetic: Sakamoto day
of week, Meeus/Jones/Butcher Easter, the same observance rules). They are checked against pandas_market_calendars when it
is installed, otherwise against HAND_CLOSURES, a literal list of NYSE full-day closures 2010-2026. The Pine knows only the
scheduled holidays; the four unscheduled closures in UNSCHEDULED are reported as months the Pine may get wrong.

The month logic (`simulate`) replays the Pine state machine over the true trading days: first bar with tdLeft <= N enters
(if tdLeft > 0 and no entry yet this month), first bar with tdLeft <= 0 exits, fallback exit on the next month's first bar.
`month_stats` mirrors the on-chart table for synthetic closes only. No price data is read anywhere in this file.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

FIRST_MONTH, LAST_MONTH = (2010, 1), (2026, 6)
DISCOVERY = (20100101, 20211231)
OUT_OF_SAMPLE = (20220101, 20260630)
HARD_END = 20260630
TWIN_K = (4, 8, 12)

# NYSE full-day closures 2010-2026 (literal list, written independently of the rule code below).
HAND_CLOSURES = [
    "2010-01-01", "2010-01-18", "2010-02-15", "2010-04-02", "2010-05-31", "2010-07-05", "2010-09-06", "2010-11-25", "2010-12-24",
    "2011-01-17", "2011-02-21", "2011-04-22", "2011-05-30", "2011-07-04", "2011-09-05", "2011-11-24", "2011-12-26",
    "2012-01-02", "2012-01-16", "2012-02-20", "2012-04-06", "2012-05-28", "2012-07-04", "2012-09-03", "2012-10-29", "2012-10-30",
    "2012-11-22", "2012-12-25",
    "2013-01-01", "2013-01-21", "2013-02-18", "2013-03-29", "2013-05-27", "2013-07-04", "2013-09-02", "2013-11-28", "2013-12-25",
    "2014-01-01", "2014-01-20", "2014-02-17", "2014-04-18", "2014-05-26", "2014-07-04", "2014-09-01", "2014-11-27", "2014-12-25",
    "2015-01-01", "2015-01-19", "2015-02-16", "2015-04-03", "2015-05-25", "2015-07-03", "2015-09-07", "2015-11-26", "2015-12-25",
    "2016-01-01", "2016-01-18", "2016-02-15", "2016-03-25", "2016-05-30", "2016-07-04", "2016-09-05", "2016-11-24", "2016-12-26",
    "2017-01-02", "2017-01-16", "2017-02-20", "2017-04-14", "2017-05-29", "2017-07-04", "2017-09-04", "2017-11-23", "2017-12-25",
    "2018-01-01", "2018-01-15", "2018-02-19", "2018-03-30", "2018-05-28", "2018-07-04", "2018-09-03", "2018-11-22", "2018-12-05",
    "2018-12-25",
    "2019-01-01", "2019-01-21", "2019-02-18", "2019-04-19", "2019-05-27", "2019-07-04", "2019-09-02", "2019-11-28", "2019-12-25",
    "2020-01-01", "2020-01-20", "2020-02-17", "2020-04-10", "2020-05-25", "2020-07-03", "2020-09-07", "2020-11-26", "2020-12-25",
    "2021-01-01", "2021-01-18", "2021-02-15", "2021-04-02", "2021-05-31", "2021-07-05", "2021-09-06", "2021-11-25", "2021-12-24",
    "2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20", "2022-07-04", "2022-09-05", "2022-11-24", "2022-12-26",
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23",
    "2023-12-25",
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28",
    "2024-12-25",
    "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04", "2025-09-01",
    "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26",
    "2026-12-25",
]
UNSCHEDULED = {"2012-10-29": "Hurricane Sandy", "2012-10-30": "Hurricane Sandy", "2018-12-05": "G.H.W. Bush mourning",
               "2025-01-09": "J. Carter mourning"}


# ---- Pine mirror (same arithmetic as the .pine file) -----------------------------------------------------------------
def idiv(a: int, b: int) -> int:
    return a // b


def dim(y: int, m: int) -> int:
    leap = (y % 4 == 0 and y % 100 != 0) or y % 400 == 0
    return (29 if leap else 28) if m == 2 else 30 if m in (4, 6, 9, 11) else 31


def dow(y: int, m: int, d: int) -> int:
    """0 = Sunday .. 6 = Saturday (Sakamoto)."""
    yy = y - 1 if m < 3 else y
    t = [0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4][m - 1]
    return (yy + idiv(yy, 4) - idiv(yy, 100) + idiv(yy, 400) + t + d) % 7


def nth_wd(y: int, m: int, wd: int, n: int) -> int:
    return 1 + (wd - dow(y, m, 1) + 7) % 7 + 7 * (n - 1)


def last_wd(y: int, m: int, wd: int) -> int:
    last = dim(y, m)
    return last - (dow(y, m, last) - wd + 7) % 7


def easter(y: int) -> tuple[int, int]:
    ea, eb, ec = y % 19, idiv(y, 100), y % 100
    ed, ee = idiv(eb, 4), eb % 4
    ef = idiv(eb + 8, 25)
    eg = idiv(eb - ef + 1, 3)
    eh = (19 * ea + eb - ed - eg + 15) % 30
    ei, ek = idiv(ec, 4), ec % 4
    el = (32 + 2 * ee + 2 * ei - eh - ek) % 7
    em = idiv(ea + 11 * eh + 22 * el, 451)
    es = eh + el - 7 * em + 114
    return idiv(es, 31), es % 31 + 1


def good_friday(y: int, m: int, d: int) -> bool:
    emo, eday = easter(y)
    gm = emo if eday > 2 else emo - 1
    gd = eday - 2 if eday > 2 else eday + 29
    return m == gm and d == gd


def fixed_obs(y: int, m: int, d: int, hm: int, hd: int, sat_to_fri: bool) -> bool:
    w = dow(y, hm, hd)
    if m != hm:
        return False
    if 1 <= w <= 5:
        return d == hd
    if w == 6:
        return sat_to_fri and d == hd - 1
    return d == hd + 1


def is_holiday(y: int, m: int, d: int) -> bool:
    return (fixed_obs(y, m, d, 1, 1, False)
            or (m == 1 and d == nth_wd(y, 1, 1, 3))
            or (m == 2 and d == nth_wd(y, 2, 1, 3))
            or good_friday(y, m, d)
            or (m == 5 and d == last_wd(y, 5, 1))
            or (y >= 2022 and fixed_obs(y, m, d, 6, 19, True))
            or fixed_obs(y, m, d, 7, 4, True)
            or (m == 9 and d == nth_wd(y, 9, 1, 1))
            or (m == 11 and d == nth_wd(y, 11, 4, 4))
            or fixed_obs(y, m, d, 12, 25, True))


def td_left(y: int, m: int, d: int) -> int:
    """Scheduled trading days strictly after (y, m, d) up to month-end (the Pine f_tdLeft)."""
    return sum(1 for dd in range(d + 1, dim(y, m) + 1) if 1 <= dow(y, m, dd) <= 5 and not is_holiday(y, m, dd))


# ---- reference calendars -------------------------------------------------------------------------------------------
def months(first=FIRST_MONTH, last=LAST_MONTH):
    y, m = first
    while (y, m) <= last:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def scheduled_holidays(y0: int = 2010, y1: int = 2026) -> set[str]:
    out, d = set(), date(y0, 1, 1)
    while d.year <= y1:
        if d.weekday() < 5 and is_holiday(d.year, d.month, d.day):
            out.add(d.isoformat())
        d += timedelta(days=1)
    return out


def reference_closures() -> tuple[set[str], str]:
    """Full-day NYSE closures 2010-2026: pandas_market_calendars if installed, else the literal hand list."""
    try:
        import pandas_market_calendars as pmc  # noqa: PLC0415
    except ImportError:
        return set(HAND_CLOSURES), "hand list (pandas_market_calendars not installed)"
    import pandas as pd  # noqa: PLC0415
    sched = pmc.get_calendar("NYSE").schedule(start_date="2010-01-01", end_date="2026-12-31")
    open_days = {d.date().isoformat() for d in sched.index}
    wk = pd.bdate_range("2010-01-01", "2026-12-31")
    return {d.date().isoformat() for d in wk if d.date().isoformat() not in open_days}, "pandas_market_calendars NYSE"


def true_days(y: int, m: int, closures: set[str]) -> list[date]:
    return [date(y, m, d) for d in range(1, dim(y, m) + 1)
            if date(y, m, d).weekday() < 5 and date(y, m, d).isoformat() not in closures]


def _key(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


# ---- Pine state machine on the true trading days ------------------------------------------------------------------
def simulate(n: int, closures: set[str]) -> dict:
    """Replays the Pine orders over 2010-01..2026-06 (window ignored: every month eligible; capped at HARD_END)."""
    per_month, pos = {}, False
    bad_last = []
    for y, m in months():
        bars = true_days(y, m, closures)
        rec = {"entries": [], "exits": [], "fallback_exits": []}
        seen_n = entered = False
        for i, d in enumerate(bars):
            tl = td_left(d.year, d.month, d.day)
            if pos and i == 0:
                rec["fallback_exits"].append(d.isoformat())
                pos = False
            elif pos and tl <= 0:
                rec["exits"].append(d.isoformat())
                pos = False
            first_n = tl <= n and not seen_n
            seen_n = seen_n or tl <= n
            if first_n and tl > 0 and not entered and not pos and _key(d) <= HARD_END:
                rec["entries"].append(d.isoformat())
                pos, entered = True, True
        if td_left(bars[-1].year, bars[-1].month, bars[-1].day) != 0:
            bad_last.append(f"{y}-{m:02d}")
        per_month[f"{y}-{m:02d}"] = rec
    return {"per_month": per_month, "bad_last_bar_months": bad_last}


def capture_dates(y: int, m: int, xs, closures: set[str], scheduled: bool) -> dict[int, str]:
    """Date of C(X) for each X: first true bar with tdLeft <= X, tdLeft from the scheduled (Pine) or the true calendar."""
    bars = true_days(y, m, closures)
    out = {}
    for x in xs:
        for i, d in enumerate(bars):
            tl = td_left(d.year, d.month, d.day) if scheduled else len(bars) - 1 - i
            if tl <= x:
                out[x] = d.isoformat()
                break
    return out


def months_touched(n: int, closures: set[str]) -> list[str]:
    """Months where any C(X) used by the signal or twins (X = 0, N, K, K+N) falls on another bar than the true calendar."""
    xs = sorted({0, n} | {k for k in TWIN_K} | {k + n for k in TWIN_K})
    return [f"{y}-{m:02d}" for y, m in months()
            if capture_dates(y, m, xs, closures, True) != capture_dates(y, m, xs, closures, False)]


def window_count(sim: dict, lo: int, hi: int) -> int:
    return sum(1 for rec in sim["per_month"].values() for e in rec["entries"] if lo <= int(e.replace("-", "")) <= hi)


# ---- table mirror on synthetic closes -----------------------------------------------------------------------------
def month_stats(dates: list[date], closes: list[float], n: int) -> list[dict]:
    """Per month: signal C(0)/C(N)-1, twins C(K)/C(K+N)-1, twin mean and paired difference (the Pine table rows a-c).
    Only closes at or before each capture bar are used. Months not seen from their first bar are excluded."""
    out, by = [], {}
    for i, d in enumerate(dates):
        by.setdefault((d.year, d.month), []).append(i)
    xs = [0, n] + [v for k in TWIN_K for v in (k, k + n)]
    for j, ((y, m), idx) in enumerate(sorted(by.items())):
        if j == 0:
            continue
        caps = {}
        for i in idx:
            tl = td_left(y, m, dates[i].day)
            for x in xs:
                if x not in caps and tl <= x:
                    caps[x] = closes[i]
        if any(x not in caps for x in xs):
            continue
        sig = caps[0] / caps[n] - 1
        tw = [caps[k] / caps[k + n] - 1 for k in TWIN_K]
        out.append({"month": f"{y}-{m:02d}", "signal": sig, "twins": tw, "twin_mean": sum(tw) / 3,
                    "paired": sig - sum(tw) / 3})
    return out


def report() -> dict:
    ref, source = reference_closures()
    sched = scheduled_holidays()
    unscheduled_ref = sorted(ref - sched)
    missing_from_ref = sorted(sched - ref)
    out = {"reference": source,
           "scheduled_rule_vs_reference": {"in_reference_not_scheduled": unscheduled_ref,
                                           "scheduled_not_in_reference": missing_from_ref,
                                           "differences_are_exactly_the_unscheduled_list":
                                               unscheduled_ref == sorted(UNSCHEDULED) and not missing_from_ref},
           "by_n": {}}
    for n in (2, 3, 5):
        sim = simulate(n, ref)
        pm = sim["per_month"]
        out["by_n"][str(n)] = {
            "months": len(pm),
            "months_with_exactly_one_entry": sum(len(r["entries"]) == 1 for r in pm.values()),
            "months_with_exactly_one_exit": sum(len(r["exits"]) == 1 for r in pm.values()),
            "fallback_exits": sum(len(r["fallback_exits"]) for r in pm.values()),
            "months_last_bar_tdLeft_not_0": sim["bad_last_bar_months"],
            "discovery_trades": window_count(sim, *DISCOVERY),
            "out_of_sample_trades": window_count(sim, *OUT_OF_SAMPLE),
            "months_scheduled_calendar_gets_wrong": months_touched(n, ref),
        }
    return out


def main() -> int:
    print(json.dumps(report(), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
