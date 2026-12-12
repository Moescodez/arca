"""MGC session calendar from Massive /futures/v1/schedules.

A normal MGC session opens 18:00 ET the prior day and closes 17:00 ET (23 hours).
Around holidays Massive lists several open and close events for one session date
(e.g. a halted holiday then a reopen), so events are paired into open intervals.
Phase 1 evaluates the registered families on the 09:30-15:59 ET window, so a session
is window-eligible only if one open interval covers 09:30 to 16:00 ET on its own date.

Massive's schedule history starts 2025-03-17. Earlier sessions have no calendar and
are admitted on complete bars alone, flagged ``calendar_unavailable``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping

import pandas as pd

ET = "America/New_York"
WINDOW_FIRST_MINUTE = 9 * 60 + 30   # 09:30 ET bar start
WINDOW_LAST_MINUTE = 15 * 60 + 59   # 15:59 ET bar start
WINDOW_MINUTES = WINDOW_LAST_MINUTE - WINDOW_FIRST_MINUTE + 1  # 390
NORMAL_HOURS = 23.0


def intervals(stamps: Iterable[tuple[str, str]]) -> tuple[list[tuple[pd.Timestamp, pd.Timestamp]], bool]:
    """Certain open intervals from time-ordered unique (timestamp, event).

    Massive marks a halt only by a later ``pre_open`` before the reopen, with no close, so the halt's
    start is unknown. An interval is therefore certain only from an ``open`` to the next event of any
    kind. Returns (intervals, well_formed); well_formed is False if the session does not end on a close.
    """
    ordered = sorted({(pd.Timestamp(t).tz_convert("UTC"), e) for t, e in stamps})
    out = [(ts, ordered[i + 1][0]) for i, (ts, e) in enumerate(ordered) if e == "open" and i + 1 < len(ordered)]
    ok = bool(ordered) and ordered[-1][1] == "close"
    return out, ok


def session_table(events: Iterable[Mapping]) -> pd.DataFrame:
    by_session: dict[str, set] = defaultdict(set)
    for e in events:
        if e.get("event") in {"open", "close", "pre_open"}:
            by_session[str(e["session_end_date"])].add((str(e["timestamp"]), e["event"]))
    rows = []
    for session, stamps in sorted(by_session.items()):
        spans, ok = intervals(stamps)
        if not spans:
            rows.append({"session": session, "open_utc": None, "close_utc": None, "hours": None, "intervals": 0,
                         "early_close": None, "window_eligible": False, "reason": "no_open_interval"})
            continue
        w0, w1 = pd.Timestamp(f"{session} 09:30", tz=ET), pd.Timestamp(f"{session} 16:00", tz=ET)
        covers = any(a <= w0 and b >= w1 for a, b in spans)
        hours = sum((b - a).total_seconds() for a, b in spans) / 3600
        last_close_et = spans[-1][1].tz_convert(ET)
        eligible = ok and covers
        reason = "ok" if eligible else ("malformed_events" if not ok else "window_not_fully_open")
        rows.append({"session": session, "open_utc": spans[0][0].isoformat(), "close_utc": spans[-1][1].isoformat(),
                     "hours": round(hours, 3), "intervals": len(spans),
                     "early_close": bool(last_close_et.hour * 60 + last_close_et.minute < 17 * 60),
                     "window_eligible": bool(eligible), "reason": reason})
    return pd.DataFrame(rows)
