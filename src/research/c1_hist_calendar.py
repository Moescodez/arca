"""NYSE regular-session calendar for TF-MNQ-C1-INDEPENDENT-02 (2019-05-06..2022-10-21), the forward protocol's rule.

Rule (forward protocol v1/v2, `reports/paper/forward/TF-PAPER-MNQ-C1-v2/CALENDAR.json`): scheduled sessions are
weekdays minus NYSE full-day holidays; NYSE 1:00 pm ET early closes stay scheduled sessions with a 12:00 CT close and
are never admitted (incomplete regular hours). C1's prior session is the previous scheduled session.

Two derivations must agree, or the calendar is refused:
1. the NYSE holiday rules (New Year's Day with Sunday -> Monday and no Saturday observance, MLK, Washington's
   Birthday, Good Friday, Memorial Day, Juneteenth from 2022, Independence Day, Labor Day, Thanksgiving, Christmas,
   Saturday -> Friday and Sunday -> Monday observance), and early closes on the day after Thanksgiving, Christmas Eve
   (a weekday and not itself a holiday) and July 3 (when July 4 falls Tuesday to Friday);
2. a literal list of NYSE closures and early closes for these dates, recorded by Claude from NYSE's published
   schedules. No unscheduled market-wide closure occurred in the window (2018-12-05 and 2025-01-09 fall outside).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

START, END = date(2019, 5, 6), date(2022, 10, 21)
LITERAL_HOLIDAYS = [
    "2019-05-27", "2019-07-04", "2019-09-02", "2019-11-28", "2019-12-25",
    "2020-01-01", "2020-01-20", "2020-02-17", "2020-04-10", "2020-05-25", "2020-07-03", "2020-09-07", "2020-11-26",
    "2020-12-25",
    "2021-01-01", "2021-01-18", "2021-02-15", "2021-04-02", "2021-05-31", "2021-07-05", "2021-09-06", "2021-11-25",
    "2021-12-24",
    "2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20", "2022-07-04", "2022-09-05",
]
LITERAL_EARLY_CLOSES = ["2019-07-03", "2019-11-29", "2019-12-24", "2020-11-27", "2020-12-24", "2021-11-26"]
SOURCE = ("NYSE regular-session calendar 2019-05-06..2022-10-21 for TF-MNQ-C1-INDEPENDENT-02, the forward protocol's "
          "rule: weekdays minus NYSE full-day holidays; NYSE 1:00 pm ET early closes kept as scheduled sessions with a "
          "12:00 CT close (never admitted, being incomplete). Derived from the NYSE holiday rules and checked equal to a "
          "literal list of NYSE closures and early closes recorded by Claude from NYSE's published schedules; the owner "
          "did not review each date. No unscheduled market-wide closure fell in the window.")


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))


def last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year, month + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def easter(y: int) -> date:                                 # anonymous Gregorian algorithm
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(y, month, (h + l - 7 * m + 114) % 31 + 1)


def observed(d: date, *, saturday_to_friday: bool = True) -> date | None:
    if d.weekday() == 5:
        return d - timedelta(days=1) if saturday_to_friday else None
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def rule_holidays(year: int) -> set[date]:
    days = {observed(date(year, 1, 1), saturday_to_friday=False), nth_weekday(year, 1, 0, 3), nth_weekday(year, 2, 0, 3),
            easter(year) - timedelta(days=2), last_weekday(year, 5, 0), observed(date(year, 7, 4)),
            nth_weekday(year, 9, 0, 1), nth_weekday(year, 11, 3, 4), observed(date(year, 12, 25))}
    if year >= 2022:
        days.add(observed(date(year, 6, 19)))
    return {d for d in days if d is not None}


def rule_early_closes(year: int, holidays: set[date]) -> set[date]:
    out = {nth_weekday(year, 11, 3, 4) + timedelta(days=1)}
    eve = date(year, 12, 24)
    if eve.weekday() < 5 and eve not in holidays:
        out.add(eve)
    if date(year, 7, 4).weekday() in (1, 2, 3, 4):
        out.add(date(year, 7, 3))
    return out


def build() -> dict:
    holidays: set[date] = set()
    early: set[date] = set()
    for y in range(START.year, END.year + 1):
        h = rule_holidays(y)
        holidays |= h
        early |= rule_early_closes(y, h)
    holidays = {d for d in holidays if START <= d <= END}
    early = {d for d in early if START <= d <= END}
    if sorted(d.isoformat() for d in holidays) != LITERAL_HOLIDAYS:
        raise ValueError("holiday rules and the literal NYSE list disagree")
    if sorted(d.isoformat() for d in early) != LITERAL_EARLY_CLOSES:
        raise ValueError("early-close rules and the literal NYSE list disagree")
    days, d = [], START
    while d <= END:
        if d.weekday() < 5 and d not in holidays:
            days.append(d.isoformat())
        d += timedelta(days=1)
    return {"source": SOURCE, "basis": "NYSE regular session 09:30-16:00 ET, C1's regular-hours window on CME equity-index futures",
            "nyse_full_holidays": LITERAL_HOLIDAYS, "early_close": {d: "12:00" for d in LITERAL_EARLY_CLOSES},
            "scheduled_sessions": days}


def write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(build(), indent=1) + "\n"
    if path.exists() and path.read_text() != text:
        raise ValueError(f"{path} exists with different content: a frozen calendar is never rewritten")
    path.write_text(text)
    return path
