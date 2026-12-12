"""23/5 US equity session labels (src/utils/equity_sessions_23x5.py). Synthetic timestamps only; no market data."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from src.utils import equity_sessions_23x5 as s
from src.utils.market_session import SessionPhase, get_market_session

ET = s.ET
UTC = timezone.utc


def et(y, m, d, hh, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET)


def test_first_overnight_session_opens_sunday_2026_12_06_at_21_00_for_monday():
    slot = s.classify(et(2026, 12, 6, 21, 0))
    assert slot.phase is s.Phase.OVERNIGHT
    assert slot.trade_date == date(2026, 12, 7)
    assert slot.regime == s.REGIME_23X5
    assert slot.limit_orders_only is True


def test_before_the_effective_moment_nothing_trades_overnight():
    assert s.classify(et(2026, 12, 6, 20, 59, 59)).phase is s.Phase.CLOSED
    old = s.classify(et(2026, 11, 29, 21, 0))                  # the Sunday before: still the 16/5 week
    assert (old.phase, old.trade_date, old.regime) == (s.Phase.CLOSED, None, s.REGIME_LEGACY)
    assert s.classify(et(2026, 11, 18, 22, 0)).phase is s.Phase.CLOSED      # a legacy weekday night
    assert s.classify(et(2026, 11, 18, 2, 0)).phase is s.Phase.CLOSED


@pytest.mark.parametrize("hh,mm,phase,td", [
    (0, 0, s.Phase.OVERNIGHT, date(2026, 12, 7)),
    (3, 59, s.Phase.OVERNIGHT, date(2026, 12, 7)),
    (4, 0, s.Phase.PREMARKET, date(2026, 12, 7)),
    (9, 29, s.Phase.PREMARKET, date(2026, 12, 7)),
    (9, 30, s.Phase.REGULAR, date(2026, 12, 7)),
    (15, 59, s.Phase.REGULAR, date(2026, 12, 7)),
    (16, 0, s.Phase.AFTERHOURS, date(2026, 12, 7)),
    (19, 59, s.Phase.AFTERHOURS, date(2026, 12, 7)),
    (20, 0, s.Phase.MAINTENANCE, None),
    (20, 59, s.Phase.MAINTENANCE, None),
    (21, 0, s.Phase.OVERNIGHT, date(2026, 12, 8)),             # rolls to the next trade date
    (23, 59, s.Phase.OVERNIGHT, date(2026, 12, 8)),
])
def test_a_full_monday_under_23x5(hh, mm, phase, td):
    slot = s.classify(et(2026, 12, 7, hh, mm))
    assert (slot.phase, slot.trade_date) == (phase, td)
    assert slot.limit_orders_only is (phase is s.Phase.OVERNIGHT)


def test_week_ends_friday_20_00_and_reopens_sunday_21_00():
    assert s.classify(et(2026, 12, 11, 19, 59)).phase is s.Phase.AFTERHOURS
    assert s.classify(et(2026, 12, 11, 20, 0)).phase is s.Phase.CLOSED       # no maintenance: no overnight follows
    assert s.classify(et(2026, 12, 11, 21, 0)).phase is s.Phase.CLOSED
    assert s.classify(et(2026, 12, 12, 2, 0)).phase is s.Phase.CLOSED        # Saturday
    assert s.classify(et(2026, 12, 13, 20, 30)).phase is s.Phase.CLOSED      # Sunday before the open
    assert s.classify(et(2026, 12, 13, 21, 0)).trade_date == date(2026, 12, 14)


def test_holidays_close_the_day_and_the_evening_before():
    hol = frozenset({date(2026, 12, 25)})
    assert s.classify(et(2026, 12, 24, 20, 30), holidays=hol).phase is s.Phase.CLOSED
    assert s.classify(et(2026, 12, 24, 21, 0), holidays=hol).phase is s.Phase.CLOSED
    assert s.classify(et(2026, 12, 25, 2, 0), holidays=hol).phase is s.Phase.CLOSED
    assert s.classify(et(2026, 12, 25, 10, 0), holidays=hol).phase is s.Phase.CLOSED
    nxt = s.classify(et(2026, 12, 27, 21, 0), holidays=hol)                 # Sunday into Monday 12-28
    assert (nxt.phase, nxt.trade_date) == (s.Phase.OVERNIGHT, date(2026, 12, 28))
    # without the holiday listed, the same evening is an ordinary overnight
    assert s.classify(et(2026, 12, 24, 21, 0)).trade_date == date(2026, 12, 25)


def test_utc_input_and_daylight_saving():
    assert s.trade_date(datetime(2026, 12, 7, 2, 0, tzinfo=UTC)) == date(2026, 12, 7)      # Sun 21:00 EST
    assert s.classify(datetime(2027, 3, 8, 2, 0, tzinfo=UTC)).trade_date == date(2027, 3, 8)    # Sun 21:00 EST
    assert s.classify(datetime(2027, 3, 8, 1, 0, tzinfo=UTC)).phase is s.Phase.CLOSED           # Sun 20:00 EST
    assert s.classify(datetime(2027, 3, 15, 1, 0, tzinfo=UTC)).trade_date == date(2027, 3, 15)  # Sun 21:00 EDT
    assert s.classify(datetime(2027, 3, 15, 0, 59, tzinfo=UTC)).phase is s.Phase.CLOSED         # Sun 20:59 EDT
    assert s.is_rth(datetime(2027, 3, 15, 13, 30, tzinfo=UTC))                                  # 09:30 EDT
    assert not s.is_rth(datetime(2027, 3, 15, 13, 29, 59, tzinfo=UTC))                          # 09:29:59 EDT
    assert s.is_rth(datetime(2027, 3, 8, 14, 30, tzinfo=UTC))                                   # 09:30 EST


def test_naive_timestamps_are_refused():
    with pytest.raises(ValueError):
        s.classify(datetime(2026, 12, 7, 10, 0))


def test_rth_is_the_default_filter():
    assert s.in_sessions(et(2026, 12, 7, 10, 0))
    for ts in (et(2026, 12, 7, 2, 0), et(2026, 12, 7, 8, 0), et(2026, 12, 7, 17, 0), et(2026, 12, 7, 22, 0)):
        assert not s.in_sessions(ts)
        assert s.in_sessions(ts, s.EXTENDED_PHASES)
    assert not s.in_sessions(et(2026, 12, 7, 20, 30), s.EXTENDED_PHASES)                # the pause never trades


def test_bounds():
    o, c = s.rth_bounds(date(2026, 12, 7))
    assert (o.isoformat(), c.isoformat()) == ("2026-12-07T09:30:00-05:00", "2026-12-07T16:00:00-05:00")
    start, end = s.overnight_bounds(date(2026, 12, 7))
    assert (start.isoformat(), end.isoformat()) == ("2026-12-06T21:00:00-05:00", "2026-12-07T04:00:00-05:00")
    assert s.overnight_bounds(date(2026, 12, 4)) is None                                # before 23/5
    assert s.overnight_bounds(date(2026, 12, 12)) is None                               # Saturday
    assert s.overnight_bounds(date(2026, 12, 25), holidays=frozenset({date(2026, 12, 25)})) is None
    # every minute inside the bounds is labelled overnight for that trade date
    t = start
    while t < end:
        assert s.trade_date(t) == date(2026, 12, 7)
        t += timedelta(minutes=1)


def test_agrees_with_the_legacy_clock_between_04_00_and_20_00():
    legacy = {SessionPhase.PREMARKET: s.Phase.PREMARKET, SessionPhase.REGULAR: s.Phase.REGULAR,
              SessionPhase.AFTERHOURS: s.Phase.AFTERHOURS}
    t = et(2026, 12, 8, 4, 0)
    while t < et(2026, 12, 8, 20, 0):
        assert s.classify(t).phase is legacy[get_market_session(t).phase]
        t += timedelta(minutes=5)
