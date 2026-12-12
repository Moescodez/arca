"""
US equity session clock (Eastern Time).

Research-only policy helper — distinguishes regular, extended, and closed sessions
so price/news fetch behavior matches market reality (e.g. weekend = last close OK).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Optional
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# US regular + common extended windows (NYSE/Nasdaq)
PREMARKET_OPEN = time(4, 0)
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
AFTERHOURS_CLOSE = time(20, 0)


class SessionPhase(str, Enum):
    REGULAR = "regular"
    PREMARKET = "premarket"
    AFTERHOURS = "afterhours"
    CLOSED = "closed"  # weekday overnight
    CLOSED_WEEKEND = "closed_weekend"


@dataclass(frozen=True)
class MarketSession:
    phase: SessionPhase
    now_et: datetime
    is_trading_day: bool
    prefer_live_quotes: bool
    news_fetch_ok: bool
    label: str

    @property
    def market_open(self) -> bool:
        return self.phase in (SessionPhase.REGULAR, SessionPhase.PREMARKET, SessionPhase.AFTERHOURS)

    @property
    def uses_last_close(self) -> bool:
        """Daily OHLCV / structure should anchor on last official close."""
        return self.phase in (SessionPhase.CLOSED, SessionPhase.CLOSED_WEEKEND)


def get_market_session(now: Optional[datetime] = None) -> MarketSession:
    """Return current US equity session phase in Eastern Time."""
    if now is None:
        now = datetime.now(ET)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=ET)
    else:
        now = now.astimezone(ET)

    wd = now.weekday()  # Mon=0 … Sun=6
    t = now.time()

    if wd >= 5:
        return MarketSession(
            phase=SessionPhase.CLOSED_WEEKEND,
            now_et=now,
            is_trading_day=False,
            prefer_live_quotes=False,
            news_fetch_ok=True,
            label="Weekend — market closed; use last session close",
        )

    if PREMARKET_OPEN <= t < REGULAR_OPEN:
        return MarketSession(
            phase=SessionPhase.PREMARKET,
            now_et=now,
            is_trading_day=True,
            prefer_live_quotes=True,
            news_fetch_ok=True,
            label="Premarket extended hours",
        )

    if REGULAR_OPEN <= t < REGULAR_CLOSE:
        return MarketSession(
            phase=SessionPhase.REGULAR,
            now_et=now,
            is_trading_day=True,
            prefer_live_quotes=True,
            news_fetch_ok=True,
            label="Regular session",
        )

    if REGULAR_CLOSE <= t < AFTERHOURS_CLOSE:
        return MarketSession(
            phase=SessionPhase.AFTERHOURS,
            now_et=now,
            is_trading_day=True,
            prefer_live_quotes=True,
            news_fetch_ok=True,
            label="After-hours extended session",
        )

    return MarketSession(
        phase=SessionPhase.CLOSED,
        now_et=now,
        is_trading_day=True,
        prefer_live_quotes=False,
        news_fetch_ok=True,
        label="Overnight — market closed; use last session close",
    )


def last_expected_trading_day(now: Optional[datetime] = None) -> date:
    """Most recent weekday with a completed 16:00 ET daily bar.

    This deliberately models the normal US equity close only.  Exchange
    holidays and early closes require a dedicated exchange calendar and are
    not inferred here.
    """
    if now is None:
        now = datetime.now(ET)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=ET)
    else:
        now = now.astimezone(ET)

    d = now.date()
    t = now.time()

    # Weekend → previous Friday
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d - timedelta(days=2)

    # A daily candle remains incomplete until the normal regular close.
    if t < REGULAR_CLOSE:
        prev = d - timedelta(days=1)
        while prev.weekday() >= 5:
            prev -= timedelta(days=1)
        return prev

    # Weekday at/after regular close → today's bar is complete.
    return d


def parse_bar_date(raw: object) -> Optional[date]:
    if raw is None:
        return None
    try:
        if hasattr(raw, "date"):
            return raw.date()  # type: ignore[union-attr]
        return datetime.fromisoformat(str(raw)[:10]).date()
    except (TypeError, ValueError):
        return None


def is_daily_bar_current(bar_date: object, now: Optional[datetime] = None) -> bool:
    """True when the daily bar matches the latest expected completed session."""
    bd = parse_bar_date(bar_date)
    if bd is None:
        return False
    return bd >= last_expected_trading_day(now)


def effective_prefer_live(prefer_live: bool, now: Optional[datetime] = None) -> bool:
    if not prefer_live:
        return False
    return get_market_session(now).prefer_live_quotes


def quote_basis_label(session: Optional[MarketSession] = None) -> str:
    session = session or get_market_session()
    if session.phase == SessionPhase.REGULAR:
        return "live_regular"
    if session.phase == SessionPhase.PREMARKET:
        return "live_premarket"
    if session.phase == SessionPhase.AFTERHOURS:
        return "live_afterhours"
    return "last_session_close"
