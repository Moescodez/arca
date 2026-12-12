"""US market session clock — regular, extended, closed."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from src.utils.market_session import (
    ET,
    SessionPhase,
    effective_prefer_live,
    get_market_session,
    is_daily_bar_current,
    last_expected_trading_day,
)


class TestMarketSession:
    def test_saturday_is_closed_weekend(self):
        sat = datetime(2026, 6, 13, 17, 22, tzinfo=ET)
        s = get_market_session(sat)
        assert s.phase == SessionPhase.CLOSED_WEEKEND
        assert s.prefer_live_quotes is False
        assert s.news_fetch_ok is True

    def test_friday_afterhours(self):
        fri = datetime(2026, 6, 12, 17, 22, tzinfo=ET)
        s = get_market_session(fri)
        assert s.phase == SessionPhase.AFTERHOURS
        assert s.prefer_live_quotes is True

    def test_regular_hours(self):
        mid = datetime(2026, 6, 12, 11, 0, tzinfo=ET)
        s = get_market_session(mid)
        assert s.phase == SessionPhase.REGULAR

    def test_last_expected_trading_day_saturday(self):
        sat = datetime(2026, 6, 13, 17, 22, tzinfo=ET)
        assert last_expected_trading_day(sat).isoformat() == "2026-06-12"

    def test_current_weekday_is_not_complete_during_regular_session(self):
        tuesday = datetime(2026, 10, 20, 14, 0, tzinfo=ET)
        assert last_expected_trading_day(tuesday).isoformat() == "2026-10-19"

    def test_current_weekday_is_complete_after_regular_close(self):
        tuesday = datetime(2026, 10, 20, 16, 1, tzinfo=ET)
        assert last_expected_trading_day(tuesday).isoformat() == "2026-10-20"

    def test_friday_bar_ok_on_saturday(self):
        sat = datetime(2026, 6, 13, 17, 22, tzinfo=ET)
        assert is_daily_bar_current("2026-06-12", sat) is True
        assert is_daily_bar_current("2026-06-11", sat) is False

    def test_effective_prefer_live_off_on_weekend(self):
        sat = datetime(2026, 6, 13, 12, 0, tzinfo=ET)
        assert effective_prefer_live(True, sat) is False
        assert effective_prefer_live(False, sat) is False
