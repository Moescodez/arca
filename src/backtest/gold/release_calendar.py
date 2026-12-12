"""Scheduled US release days (Employment Situation, CPI; all 08:30 ET) for forward MGC sessions. Owner approved 2026-11-05.

F1's frozen list (f1_spec.ANNOUNCEMENT_DAYS) ends 2026-06-10, so every forward session would get ann = 0, including
real release days such as 2026-12-04 and 2026-12-10. This module holds the official schedule for 2026-11 onward, read
from the BLS schedule pages on 2026-11-04 (captures and hashes in
reports/futures/claude_research/gold_release_calendar_v2/sources/).

Used by GOLD-F1-DELAYED-REPLAY-v2 (which supersedes v1 before v1 produced any forecast) and GOLD-F1S-EXITS-SPEC-v1.
The F1 model and its coefficients do not change: `ann` is a calendar input, known before each session.

Rule for use: a session's flag comes from the schedule as published before that session. BLS revises the calendar
"usually at least a week before" a release; any change (for example a delay) is appended as a new version, never
edited in place.
"""

from __future__ import annotations

from src.backtest.gold import f1_spec

VERSION = "GOLD-RELEASE-CALENDAR-v2"
READ_ON = "2026-11-04"
SOURCES = {
    "employment_situation": {"url": "https://www.bls.gov/schedule/news_release/empsit.htm",
                             "capture_sha256": "c808cfc686922d446cf2f25cf815bf03a60ec9d4045e3d8a94b16e8c86cb4ea9"},
    "cpi": {"url": "https://www.bls.gov/schedule/news_release/cpi.htm",
            "capture_sha256": "af1bb8c30cdc05cda72f5a5052096ddf99b4677da5c11060039099ed1256eb23"},
}

EMPLOYMENT_SITUATION_FORWARD = ["2026-11-06", "2026-12-04", "2027-01-08", "2027-02-05", "2027-03-05", "2027-04-02", "2027-05-07",
                                "2027-06-04", "2027-07-02", "2027-08-06", "2027-09-03", "2027-10-08", "2027-11-05", "2027-12-03"]
CPI_FORWARD = ["2026-11-10", "2026-12-10", "2027-01-13", "2027-02-11", "2027-03-10", "2027-04-13", "2027-05-12", "2027-06-10",
               "2027-07-14", "2027-08-11", "2027-09-14", "2027-10-14", "2027-11-10", "2027-12-10"]
FORWARD_FROM = "2026-11-02"   # first forward session; 2026-07-01 to 10-30 is the sealed holdout and is not covered here


def forward_release_days() -> list[str]:
    return sorted(set(EMPLOYMENT_SITUATION_FORWARD) | set(CPI_FORWARD))


def announcement_days() -> set[str]:
    """F1's frozen 2025 to 2026-H1 list plus the forward schedule. Holdout dates are deliberately absent."""
    return set(f1_spec.ANNOUNCEMENT_DAYS) | set(forward_release_days())
