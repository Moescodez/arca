"""
Canonical market data policy — single source of truth for price/OHLCV handling.
"""

from __future__ import annotations

# OHLCV: Yahoo via yfinance with auto_adjust=True (split/dividend adjusted series).
OHLCV_PROVIDER = "yahoo"
OHLCV_ADJUSTMENT = "yfinance_auto_adjust_true"

# Live quote priority when API keys are present.
LIVE_QUOTE_PRIORITY = (
    "polygon_snapshot",
    "yahoo_fast_info",
    "yahoo_history_fallback",
    "last_bar_close_only",
)

# How far live quote may diverge from last daily close before warning/block.
LIVE_VS_CLOSE_WARN_PCT = 2.0
LIVE_VS_CLOSE_BAD_PCT = 8.0

# Daily bar staleness (calendar days since last bar).
STALE_BAR_WARN_DAYS = 2
STALE_BAR_BAD_DAYS = 5

# Scan-time cache TTL (seconds) — lower during live scans for fresher quotes.
SCAN_CACHE_TTL_SECONDS = 90

# Fields that must be present on every ranked opportunity record.
REQUIRED_MARKET_DATA_FIELDS = (
    "current_price",
    "latest_close",
    "price_source",
    "latest_bar_date",
    "data_freshness",
    "ohlcv_adjustment_policy",
)
