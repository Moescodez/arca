"""Deterministic synthetic NQ sessions in the collector's raw format, for the launch rehearsal. Made-up prices only.

Patterns repeat every four sessions: a flat day (range +/- 0.5), a long sweep of the prior low at 09:57 that closes
back inside at 10:00 and then rises, a flat day, and a short sweep that then falls. `gap_day` is a long sweep followed
by a 200-point gap down at 10:10: a stop far beyond its plan."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

KINDS = ("flat", "long", "flat", "short")


def weekdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def bars(kind: str, base: float = 20000.0) -> list[tuple]:
    rows = [(base, base + .5, base - .5, base)] * 390
    if kind == "flat":
        return rows
    sign = 1 if kind in ("long", "gap") else -1
    rows = list(rows)
    o, h, lo, c = rows[27]
    rows[27] = (o, h + 1.0, lo, c) if sign == -1 else (o, h, lo - 1.0, c)
    for i in range(30, 390):
        close = base + sign * 0.25 * (i - 29) - (200.0 if kind == "gap" and i >= 40 else 0.0)
        open_ = close - sign * 0.25 if not (kind == "gap" and i == 40) else close
        rows[i] = (open_, max(open_, close) + .25, min(open_, close) - .25, close)
    return rows


def raw(day: str, kind: str, contract: str = "NQZ6") -> pd.DataFrame:
    et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
    b = bars(kind)
    return pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": [x[0] for x in b],
                         "high": [x[1] for x in b], "low": [x[2] for x in b], "close": [x[3] for x in b],
                         "volume": 100, "session_end_date": day, "ticker": contract, "transactions": 10,
                         "dollar_volume": 1.0})


def kinds(n: int, gap_index: int | None = None) -> list[str]:
    out = [KINDS[i % 4] for i in range(n)]
    if gap_index is not None:
        out[gap_index] = "gap"
    return out
