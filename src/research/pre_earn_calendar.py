"""NYSE sessions for the PRE-EARN studies (2023-09..2026-06). A fixed list, so counts and downloads need no network.

Full-day closures and 13:00 early closes, from the NYSE holiday schedule (2025-01-09: national day of mourning).
The engine checks this list against the sessions Massive actually serves and stops on any difference.
"""
from __future__ import annotations

from datetime import date, timedelta

NYSE_HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2023-09-04", "2023-11-23", "2023-12-25",
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02",
    "2024-11-28", "2024-12-25",
    "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
))
EARLY_CLOSES = frozenset(date.fromisoformat(d) for d in (
    "2023-11-24", "2024-07-03", "2024-11-29", "2024-12-24", "2025-07-03", "2025-11-28", "2025-12-24",
))
COVERED = (date(2023, 9, 1), date(2026, 6, 30))


def sessions(start: date, end: date) -> list[date]:
    if start < COVERED[0] or end > COVERED[1]:
        raise ValueError(f"calendar covers {COVERED[0]}..{COVERED[1]} only")
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in NYSE_HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out
