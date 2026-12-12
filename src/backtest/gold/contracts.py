"""MGC contract windows and front-month rolls.

Rules, fixed before any bar is read:
- Only outrights in the liquid months (G, J, M, Q, Z; V dropped in roll rule v2). Spreads such as ``MGCZ4-MGCG5`` are dropped.
- First notice day (FND) is the last business day of the month before the delivery month (COMEX gold rule).
  Holidays are taken from the session calendar when given, else weekdays are used.
- Front contract for a session = the liquid outright with the larger volume in the *prior* session, moving
  only forward, and forced off a contract no later than ``FORCED_ROLL_BUSINESS_DAYS`` before its FND.
- The roll session itself is excluded from evaluation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Mapping, Sequence

from src.backtest.gold.specs import LIQUID_MONTHS, MONTH_CODES

OUTRIGHT = re.compile(r"^MGC([FGHJKMNQUVXZ])(\d)$")
FORCED_ROLL_BUSINESS_DAYS = 3  # roll rule v2; v1 used 2
WINDOW_LEAD_DAYS = 75  # download each contract from this many days before the previous FND, for volume overlap


@dataclass(frozen=True)
class Contract:
    ticker: str
    year: int
    month: int
    first_notice: date
    last_trade: date | None = None


def parse_outright(ticker: str, near_year: int) -> tuple[int, int] | None:
    match = OUTRIGHT.fullmatch(ticker)
    if not match:
        return None
    month = MONTH_CODES[match.group(1)]
    digit = int(match.group(2))
    decade = near_year - near_year % 10
    candidates = [decade - 10 + digit, decade + digit, decade + 10 + digit]
    year = min(candidates, key=lambda y: abs(y - near_year))
    return year, month


def last_business_day(year: int, month: int, holidays: Iterable[date] = ()) -> date:
    closed = set(holidays)
    day = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    while day.weekday() >= 5 or day in closed:
        day -= timedelta(days=1)
    return day


def first_notice_day(year: int, month: int, holidays: Iterable[date] = ()) -> date:
    prior_year, prior_month = (year - 1, 12) if month == 1 else (year, month - 1)
    return last_business_day(prior_year, prior_month, holidays)


def business_days_before(day: date, n: int, holidays: Iterable[date] = ()) -> date:
    closed = set(holidays)
    while n > 0:
        day -= timedelta(days=1)
        if day.weekday() < 5 and day not in closed:
            n -= 1
    return day


def liquid_contracts(metadata: Iterable[Mapping], start: date, end: date, holidays: Iterable[date] = ()) -> list[Contract]:
    """Liquid outrights whose life overlaps [start, end], plus the next one, from Massive contract metadata."""
    seen: dict[str, Contract] = {}
    for row in metadata:
        ticker = str(row.get("ticker", ""))
        last = row.get("last_trade_date")
        last_trade = date.fromisoformat(str(last)[:10]) if last else None
        parsed = parse_outright(ticker, (last_trade or start).year)
        if not parsed:
            continue
        year, month = parsed
        if month not in LIQUID_MONTHS.values():
            continue
        seen[ticker] = Contract(ticker, year, month, first_notice_day(year, month, holidays), last_trade)
    ordered = sorted(seen.values(), key=lambda c: (c.year, c.month))
    keep = [c for c in ordered if c.first_notice >= start]
    if not keep:
        return []
    upto = [c for c in keep if c.first_notice <= end + timedelta(days=62)]
    return upto or keep[:1]


def download_windows(contracts: Sequence[Contract], start: date, end: date) -> list[tuple[Contract, date, date]]:
    """(contract, first day, last day) to request. Overlap covers the volume comparison before each roll."""
    windows = []
    for i, c in enumerate(contracts):
        lead_from = contracts[i - 1].first_notice if i else start
        first = max(start, lead_from - timedelta(days=WINDOW_LEAD_DAYS)) if i else start
        last = min(end, c.first_notice)
        if first <= last:
            windows.append((c, first, last))
    return windows


def select_front(sessions: Sequence[str], volume: Mapping[tuple[str, str], float], contracts: Sequence[Contract],
                 holidays: Iterable[date] = ()) -> list[dict]:
    """Front contract per session from prior-session volume. ``volume[(session, ticker)]`` is session volume.

    Returns one row per session: session, contract, roll_event, reason.
    """
    holidays = list(holidays)
    deadline = {c.ticker: business_days_before(c.first_notice, FORCED_ROLL_BUSINESS_DAYS, holidays) for c in contracts}
    order = [c.ticker for c in contracts]
    rows, current, previous_session = [], None, None
    for session in sessions:
        day = date.fromisoformat(session)
        alive = [t for t in order if day <= deadline[t]]
        if not alive:
            rows.append({"session": session, "contract": None, "roll_event": False, "reason": "no_live_contract"})
            continue
        if current is None or current not in alive:
            forced = current is not None
            current = alive[0]  # earlier contracts are past their deadline, so this is the nearest live one
            rows.append({"session": session, "contract": current, "roll_event": forced,
                         "reason": "forced_before_fnd" if forced else "start"})
            previous_session = session
            continue
        reason, roll = "hold", False
        idx = order.index(current)
        if previous_session is not None and idx + 1 < len(order) and order[idx + 1] in alive:
            nxt = order[idx + 1]
            if volume.get((previous_session, nxt), 0.0) > volume.get((previous_session, current), 0.0):
                current, reason, roll = nxt, "prior_session_volume", True
        rows.append({"session": session, "contract": current, "roll_event": roll, "reason": reason})
        previous_session = session
    return rows
