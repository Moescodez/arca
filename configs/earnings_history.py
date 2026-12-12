"""Persistent earnings history cache — quarterly release dates for backtest and catalyst."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EARNINGS_HISTORY_CACHE_DIR = REPO_ROOT / "data" / "cache" / "earnings_history"
# Refresh if older than 7 days (AV daily quota makes live refresh expensive)
EARNINGS_HISTORY_TTL_SEC = 7 * 24 * 3600

DEFAULT_LISTING_DATE = "2020-09-01"

SOURCE_ALPHA_VANTAGE = "alpha_vantage_reported_date"
SOURCE_FINNHUB_CALENDAR = "finnhub_calendar"
SOURCE_FINNHUB_CACHE = "finnhub_cache"
SOURCE_YAHOO = "yahoo_earnings_dates"
SOURCE_RUNUP_REPORT = "earnings_runup_report"
