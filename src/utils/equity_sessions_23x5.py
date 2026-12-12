"""US equity sessions under 23/5 trading (from Sunday 2026-12-06 21:00 ET), for intraday equity collectors.

Nasdaq, NYSE Arca, Cboe EDGX, MEMX and 24X moved to 23/5 on Sunday 2026-12-06 at 21:00 ET (owner's note,
2026-12-09; launch and the SIP's extended hours confirmed in public reporting the same day). A trade date T now has:

    Overnight     21:00 ET on the calendar day before T  ->  04:00 ET on T   (limit orders only)
    Pre-market    04:00 -> 09:30 ET on T
    Regular (RTH) 09:30 -> 16:00 ET on T                                      <- the default everywhere
    After-hours   16:00 -> 20:00 ET on T
    Maintenance   20:00 -> 21:00 ET  (no trading; belongs to no trade date)

So a print at 21:00-23:59 ET belongs to the NEXT trade date, and Sunday 21:00 opens Monday's trade date. The week
ends Friday 20:00; nothing trades again until Sunday 21:00. Before 2026-12-06 21:00 the old 16/5 day applies (no
overnight session and no maintenance pause on the exchanges).

This module only labels timestamps. It does not change `src/utils/market_session.py`, the CYBORG rules or any
frozen strategy, and every helper defaults to the regular session. Exchange holidays are not inferred: pass them
in `holidays`. Assumption, not checked against exchange notices: an overnight session runs only into a trade date
that is itself a session, so the evening before a holiday is closed. Early closes (13:00) are not modelled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import AbstractSet, Iterable, Optional
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

EFFECTIVE_FROM = datetime(2026, 12, 6, 21, 0, tzinfo=ET)    # first overnight session, for trade date 2026-12-07

OVERNIGHT_OPEN = time(21, 0)          # on the calendar day before the trade date
OVERNIGHT_CLOSE = time(4, 0)
PREMARKET_OPEN = time(4, 0)
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
AFTERHOURS_CLOSE = time(20, 0)
MAINTENANCE_START = time(20, 0)
MAINTENANCE_END = time(21, 0)

REGIME_23X5 = "23x5"
REGIME_LEGACY = "legacy_16x5"


class Phase(str, Enum):
    OVERNIGHT = "overnight"
    PREMARKET = "premarket"
    REGULAR = "regular"
    AFTERHOURS = "afterhours"
    MAINTENANCE = "maintenance"
    CLOSED = "closed"


DEFAULT_PHASES: frozenset[Phase] = frozenset({Phase.REGULAR})
EXTENDED_PHASES: frozenset[Phase] = frozenset({Phase.OVERNIGHT, Phase.PREMARKET, Phase.REGULAR, Phase.AFTERHOURS})


@dataclass(frozen=True)
class SessionSlot:
    phase: Phase
    trade_date: Optional[date]          # None when nothing trades (closed or maintenance)
    regime: str                         # REGIME_23X5 or REGIME_LEGACY
    limit_orders_only: bool             # True overnight only

    @property
    def is_rth(self) -> bool:
        return self.phase is Phase.REGULAR


def to_et(ts: datetime) -> datetime:
    """The timestamp in Eastern Time. A naive timestamp is refused: a collector must say which clock it used."""
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError(f"naive timestamp {ts.isoformat()}: attach a time zone (UTC or America/New_York)")
    return ts.astimezone(ET)


def is_trade_date(d: date, holidays: AbstractSet[date] = frozenset()) -> bool:
    """A weekday that is not a listed holiday."""
    return d.weekday() < 5 and d not in holidays


def _regime(et: datetime) -> str:
    return REGIME_23X5 if et >= EFFECTIVE_FROM else REGIME_LEGACY


def _overnight_into(d: date, holidays: AbstractSet[date]) -> Optional[date]:
    """The trade date that an overnight session opening at 21:00 ET on calendar day d feeds, or None."""
    if datetime.combine(d, OVERNIGHT_OPEN, tzinfo=ET) < EFFECTIVE_FROM:
        return None
    nxt = d + timedelta(days=1)
    return nxt if is_trade_date(nxt, holidays) else None


def classify(ts: datetime, *, holidays: AbstractSet[date] = frozenset()) -> SessionSlot:
    """The session phase and trade date of one timestamp."""
    et = to_et(ts)
    d, t, regime = et.date(), et.time(), _regime(et)
    closed = SessionSlot(Phase.CLOSED, None, regime, False)

    if t >= OVERNIGHT_OPEN:                                   # 21:00-23:59: the next trade date's overnight
        target = _overnight_into(d, holidays)
        return SessionSlot(Phase.OVERNIGHT, target, regime, True) if target else closed
    if t < OVERNIGHT_CLOSE:                                   # 00:00-03:59: the same calendar day's overnight
        if regime == REGIME_23X5 and is_trade_date(d, holidays):
            return SessionSlot(Phase.OVERNIGHT, d, regime, True)
        return closed
    if not is_trade_date(d, holidays):
        return closed
    if t < REGULAR_OPEN:
        return SessionSlot(Phase.PREMARKET, d, regime, False)
    if t < REGULAR_CLOSE:
        return SessionSlot(Phase.REGULAR, d, regime, False)
    if t < AFTERHOURS_CLOSE:
        return SessionSlot(Phase.AFTERHOURS, d, regime, False)
    # 20:00-20:59 on a trade date: the pause before the next overnight, if one follows (not on Friday or a holiday eve)
    if _overnight_into(d, holidays):
        return SessionSlot(Phase.MAINTENANCE, None, regime, False)
    return closed


def trade_date(ts: datetime, *, holidays: AbstractSet[date] = frozenset()) -> Optional[date]:
    """The trade date a print at ts belongs to (21:00-23:59 ET rolls forward), or None when nothing trades."""
    return classify(ts, holidays=holidays).trade_date


def is_rth(ts: datetime, *, holidays: AbstractSet[date] = frozenset()) -> bool:
    return classify(ts, holidays=holidays).phase is Phase.REGULAR


def in_sessions(ts: datetime, phases: Iterable[Phase] = DEFAULT_PHASES, *,
                holidays: AbstractSet[date] = frozenset()) -> bool:
    """True when ts falls in one of the phases. The default is the regular session only."""
    return classify(ts, holidays=holidays).phase in frozenset(phases)


def rth_bounds(day: date) -> tuple[datetime, datetime]:
    """Regular-session open and close of a trade date, in ET (half-open: [open, close))."""
    return datetime.combine(day, REGULAR_OPEN, tzinfo=ET), datetime.combine(day, REGULAR_CLOSE, tzinfo=ET)


def overnight_bounds(day: date, *, holidays: AbstractSet[date] = frozenset()) -> Optional[tuple[datetime, datetime]]:
    """The overnight session that feeds trade date `day`: 21:00 ET the calendar day before to 04:00 ET on `day`.
    None before 23/5, or when `day` is not a trade date."""
    if not is_trade_date(day, holidays):
        return None
    start = datetime.combine(day - timedelta(days=1), OVERNIGHT_OPEN, tzinfo=ET)
    if start < EFFECTIVE_FROM:
        return None
    return start, datetime.combine(day, OVERNIGHT_CLOSE, tzinfo=ET)
