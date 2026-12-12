"""Scan and system-check performance limits (timeouts only — no scoring changes)."""

from __future__ import annotations

import os


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(0.5, float(raw))
    except ValueError:
        return default


SCAN_NEWS_REQUEST_TIMEOUT_SEC = _float_env("SCAN_NEWS_REQUEST_TIMEOUT_SEC", 8.0)
SCAN_SENTIMENT_TICKER_TIMEOUT_SEC = _float_env("SCAN_SENTIMENT_TICKER_TIMEOUT_SEC", 12.0)
SCAN_QUOTE_TIMEOUT_SEC = _float_env("SCAN_QUOTE_TIMEOUT_SEC", 6.0)
SCAN_OHLCV_TIMEOUT_SEC = _float_env("SCAN_OHLCV_TIMEOUT_SEC", 45.0)
SCAN_TICKER_TIMEOUT_SEC = _float_env("SCAN_TICKER_TIMEOUT_SEC", 60.0)

# Fast scan mode uses tighter timeouts; OHLCV must cover IndicatorEngine minimum (50 daily bars).
# 1mo (~22 bars) produced default snapshots (price=0, date=N/A) → all tickers graded No Trade.
FAST_SCAN_OHLCV_PERIOD = "3mo"
FAST_SCAN_OHLCV_TIMEOUT_SEC = min(SCAN_OHLCV_TIMEOUT_SEC, 25.0)
DEFAULT_SCAN_OHLCV_PERIOD = "3mo"
