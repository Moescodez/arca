"""CHART-WATCHER1 — multi-timeframe chart monitoring configuration."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHART_WATCH_CACHE_DIR = REPO_ROOT / "data" / "cache" / "chart_watch"
CHART_EVENTS_DIR = REPO_ROOT / "data" / "research" / "chart_events"
CHART_WATCH_REPORTS_DIR = REPO_ROOT / "reports"
TRADINGVIEW_ALERTS_PATH = REPO_ROOT / "data" / "research" / "tradingview_alerts.jsonl"

SUPPORTED_TIMEFRAMES = ("5m", "15m", "30m", "45m", "1h", "1D", "1W")

# Yahoo period/interval; 45m resampled from 15m when direct interval unavailable
TIMEFRAME_CONFIG = {
    "5m": {"period": "5d", "interval": "5m", "resample_from": None},
    "15m": {"period": "5d", "interval": "15m", "resample_from": None},
    "30m": {"period": "1mo", "interval": "30m", "resample_from": None},
    "45m": {"period": "5d", "interval": "15m", "resample_from": "45min"},
    "1h": {"period": "60d", "interval": "1h", "resample_from": None},
    "1D": {"period": "6mo", "interval": "1d", "resample_from": None},
    "1W": {"period": "2y", "interval": "1wk", "resample_from": None},
}

DEFAULT_WATCH_TIMEFRAMES = ("45m", "1D")
DEFAULT_WATCH_TICKERS = ("PLTR", "AMD", "NVDA", "META", "TSLA")

EVENT_TYPES = (
    "price_reclaimed_vwap",
    "price_lost_vwap",
    "price_crossed_sma20",
    "price_crossed_ema20",
    "price_crossed_ema50",
    "rsi_reclaimed_50",
    "rsi_lost_50",
    "volume_spike",
    "resistance_break_attempt",
    "support_test",
    "support_break",
    "falling_wedge_candidate",
    "falling_wedge_breakout_candidate",
    "rising_wedge_candidate",
    "bull_flag_candidate",
    "bear_flag_candidate",
    "double_bottom_candidate",
    "double_top_candidate",
    "bullish_rsi_divergence_candidate",
    "bearish_rsi_divergence_candidate",
    "trend_shift_bullish",
    "trend_shift_bearish",
    "risk_plan_level_touched",
    "target_zone_near",
    "invalidation_zone_near",
)

RESEARCH_ONLY_NOTE = (
    "Research-only chart observation — not a trade signal. "
    "Manual review required before any decision."
)
