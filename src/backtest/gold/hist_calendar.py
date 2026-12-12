"""Calendars for the Databento 2018-2024 dataset, all known before each session (GOLD-G3-QUIET-SPEC-v1).

1. Holiday rule (the spec's calendar): a session is excluded if its date is a US federal holiday as observed, Good Friday,
   the day after Thanksgiving, 24 December or 31 December. Rule-based, so it needs no exchange schedule and reads no bars.
   Business-day counting for first notice days uses the federal holidays and Good Friday.
2. GOLD-RELEASE-CALENDAR-v3: Employment Situation and CPI release dates (08:30 ET) from the BLS archives, read 2026-11-05
   (capture: reports/futures/claude_research/gold_release_calendar_v3/sources/bls_archive_dates_2026-11-05.json).
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from pandas.tseries.holiday import GoodFriday, USFederalHolidayCalendar

RELEASE_VERSION = "GOLD-RELEASE-CALENDAR-v3"
RELEASE_CAPTURE_SHA256 = "78e371ef2a7421d0d7ea77d44d9e08326a781d29a09ec88efd53756aab5fd398"
EMPLOYMENT_SITUATION = ["2018-07-06", "2018-08-03", "2018-09-07", "2018-10-05", "2018-11-02", "2018-12-07", "2019-01-04", "2019-02-01",
                        "2019-03-08", "2019-04-05", "2019-05-03", "2019-06-07", "2019-07-05", "2019-08-02", "2019-09-06", "2019-10-04",
                        "2019-11-01", "2019-12-06", "2020-01-10", "2020-02-07", "2020-03-06", "2020-04-03", "2020-05-08", "2020-06-05",
                        "2020-07-02", "2020-08-07", "2020-09-04", "2020-10-02", "2020-11-06", "2020-12-04", "2021-01-08", "2021-02-05",
                        "2021-03-05", "2021-04-02", "2021-05-07", "2021-06-04", "2021-07-02", "2021-08-06", "2021-09-03", "2021-10-08",
                        "2021-11-05", "2021-12-03", "2022-01-07", "2022-02-04", "2022-03-04", "2022-04-01", "2022-05-06", "2022-06-03",
                        "2022-07-08", "2022-08-05", "2022-09-02", "2022-10-07", "2022-11-04", "2022-12-02", "2023-01-06", "2023-02-03",
                        "2023-03-10", "2023-04-07", "2023-05-05", "2023-06-02", "2023-07-07", "2023-08-04", "2023-09-01", "2023-10-06",
                        "2023-11-03", "2023-12-08", "2024-01-05", "2024-02-02", "2024-03-08", "2024-04-05", "2024-05-03", "2024-06-07",
                        "2024-07-05", "2024-08-02", "2024-09-06", "2024-10-04"]
CPI = ["2018-07-12", "2018-08-10", "2018-09-13", "2018-10-11", "2018-11-14", "2018-12-12", "2019-01-11", "2019-02-13", "2019-03-12",
       "2019-04-10", "2019-05-10", "2019-06-12", "2019-07-11", "2019-08-13", "2019-09-12", "2019-10-10", "2019-11-13", "2019-12-11",
       "2020-01-14", "2020-02-13", "2020-03-11", "2020-04-10", "2020-05-12", "2020-06-10", "2020-07-14", "2020-08-12", "2020-09-11",
       "2020-10-13", "2020-11-12", "2020-12-10", "2021-01-13", "2021-02-10", "2021-03-10", "2021-04-13", "2021-05-12", "2021-06-10",
       "2021-07-13", "2021-08-11", "2021-09-14", "2021-10-13", "2021-11-10", "2021-12-10", "2022-01-12", "2022-02-10", "2022-03-10",
       "2022-04-12", "2022-05-11", "2022-06-10", "2022-07-13", "2022-08-10", "2022-09-13", "2022-10-13", "2022-11-10", "2022-12-13",
       "2023-01-12", "2023-02-14", "2023-03-14", "2023-04-12", "2023-05-10", "2023-06-13", "2023-07-12", "2023-08-10", "2023-09-13",
       "2023-10-12", "2023-11-14", "2023-12-12", "2024-01-11", "2024-02-13", "2024-03-12", "2024-04-10", "2024-05-15", "2024-06-12",
       "2024-07-11", "2024-08-14", "2024-09-11", "2024-10-10"]


def announcement_days() -> set[str]:
    return set(EMPLOYMENT_SITUATION) | set(CPI)


def federal_and_good_friday(start: str, end: str) -> dict[str, str]:
    cal = USFederalHolidayCalendar()
    out = {d.date().isoformat(): name for d, name in cal.holidays(start, end, return_name=True).items()}
    for d in GoodFriday.dates(start, end):
        out[d.date().isoformat()] = "Good Friday"
    return out


def excluded_sessions(start: str, end: str) -> dict[str, str]:
    """Session dates the spec's holiday rule excludes, with the reason. Weekends are not sessions and are not listed."""
    out = federal_and_good_friday(start, end)
    for d, name in list(out.items()):
        if name == "Thanksgiving Day":
            out[(date.fromisoformat(d) + timedelta(days=1)).isoformat()] = "day after Thanksgiving"
    for y in range(int(start[:4]), int(end[:4]) + 1):
        for md, name in (("12-24", "24 December"), ("12-31", "31 December")):
            d = f"{y}-{md}"
            if start <= d <= end:
                out.setdefault(d, name)
    return {d: n for d, n in sorted(out.items()) if start <= d <= end and pd.Timestamp(d).dayofweek < 5}


def business_holidays(start: str, end: str) -> list[date]:
    """Closed days for business-day counting (first notice day and the forced-roll deadline)."""
    return sorted(date.fromisoformat(d) for d in federal_and_good_friday(start, end))
