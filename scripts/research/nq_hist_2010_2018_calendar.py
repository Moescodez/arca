#!/usr/bin/env python3
"""NYSE regular-session calendar 2010-06-07..2018-12-31 for the NQ 2010-2018 admission (LEVEL-DEPLETION v3).
Same rule as the 2019-2022 calendar (src/research/c1_hist_calendar.py, reused unchanged): weekdays minus NYSE full-day
holidays; NYSE 1:00 pm ET early closes stay scheduled and are never admitted (incomplete regular hours).
Two derivations must agree or nothing is written: (1) the holiday rules plus the window's two unscheduled market-wide closures
(Hurricane Sandy 2012-10-29/30; national day of mourning for President G. H. W. Bush 2018-12-05); (2) a literal list
recorded by Claude from NYSE's published historical schedules. The owner did not review each date.

    .venv/bin/python scripts/research/nq_hist_2010_2018_calendar.py
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.c1_hist_calendar import rule_early_closes, rule_holidays  # noqa: E402

START, END = date(2010, 6, 7), date(2018, 12, 31)
UNSCHEDULED = {"2012-10-29", "2012-10-30", "2018-12-05"}
LITERAL_HOLIDAYS = [
    "2010-07-05", "2010-09-06", "2010-11-25", "2010-12-24",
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
]
LITERAL_EARLY_CLOSES = ["2010-11-26", "2011-11-25", "2012-07-03", "2012-11-23", "2012-12-24", "2013-07-03", "2013-11-29",
                        "2013-12-24", "2014-07-03", "2014-11-28", "2014-12-24", "2015-11-27", "2015-12-24", "2016-11-25",
                        "2017-07-03", "2017-11-24", "2018-07-03", "2018-11-23", "2018-12-24"]
OUT = ROOT / "configs/calendars/nyse_rth_2010-06-07_2018-12-31_nq_hist_v1.json"


def build() -> dict:
    hol, early = set(), set()
    for y in range(START.year, END.year + 1):
        h = rule_holidays(y)
        hol |= h
        early |= rule_early_closes(y, h)
    hol = {d.isoformat() for d in hol if START <= d <= END} | UNSCHEDULED
    early = {d.isoformat() for d in early if START <= d <= END}
    if sorted(hol) != LITERAL_HOLIDAYS:
        raise SystemExit(f"holiday rules and literal list disagree: {sorted(set(hol) ^ set(LITERAL_HOLIDAYS))}")
    if sorted(early) != LITERAL_EARLY_CLOSES:
        raise SystemExit(f"early-close rules and literal list disagree: {sorted(set(early) ^ set(LITERAL_EARLY_CLOSES))}")
    days, d = [], START
    while d <= END:
        if d.weekday() < 5 and d.isoformat() not in hol:
            days.append(d.isoformat())
        d += timedelta(days=1)
    return {"source": "NYSE regular-session calendar 2010-06-07..2018-12-31 for the NQ 2010-2018 admission: weekdays minus NYSE "
                      "full-day holidays and the unscheduled closures 2012-10-29/30 (Hurricane Sandy) and 2018-12-05 (national day "
                      "of mourning); NYSE 1:00 pm ET early closes kept as scheduled sessions with a 12:00 CT close (never admitted). "
                      "Rule-derived and checked equal to a literal list recorded by Claude from NYSE's published schedules; the owner "
                      "did not review each date.",
            "basis": "NYSE regular session 09:30-16:00 ET on CME equity-index futures",
            "nyse_full_holidays": LITERAL_HOLIDAYS, "unscheduled_closures": sorted(UNSCHEDULED),
            "early_close": {x: "12:00" for x in LITERAL_EARLY_CLOSES}, "scheduled_sessions": days}


if __name__ == "__main__":
    text = json.dumps(build(), indent=1) + "\n"
    if OUT.exists() and OUT.read_text() != text:
        raise SystemExit(f"{OUT} exists with different content: a frozen calendar is never rewritten")
    OUT.write_text(text)
    print(OUT, len(json.loads(text)["scheduled_sessions"]), "scheduled sessions")
