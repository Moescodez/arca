"""Phase 10 — canonical multi-timeframe chart configuration."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# All supported research chart timeframes (display order)
SUPPORTED_TIMEFRAMES: Tuple[str, ...] = (
    "1m",
    "5m",
    "15m",
    "30m",
    "1h",
    "4h",
    "1D",
    "1W",
    "1M",
)

DEFAULT_TIMEFRAME = "1D"
DEFAULT_SCAN_TIMEFRAMES: Tuple[str, ...] = ("15m", "1h", "1D", "1W")

# Status codes returned by chart loader
STATUS_DATA_OK = "DATA_OK"
STATUS_TIMEFRAME_UNSUPPORTED = "TIMEFRAME_UNSUPPORTED"
STATUS_PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
STATUS_INSUFFICIENT_BARS = "INSUFFICIENT_BARS"
STATUS_STALE_DATA = "STALE_DATA"

TIMEFRAME_SPECS: Dict[str, Dict[str, Any]] = {
    "1m": {
        "yahoo_period": "5d",
        "yahoo_interval": "1m",
        "resample_from": None,
        "lookback_days_min": 1,
        "lookback_days_max": 5,
        "min_bars": 100,
        "max_bars": 2000,
        "freshness_hours": 24,
        "intraday_required": True,
        "vwap_supported": True,
    },
    "5m": {
        "yahoo_period": "15d",
        "yahoo_interval": "5m",
        "resample_from": None,
        "lookback_days_min": 5,
        "lookback_days_max": 15,
        "min_bars": 100,
        "max_bars": 2500,
        "freshness_hours": 24,
        "intraday_required": True,
        "vwap_supported": True,
    },
    "15m": {
        "yahoo_period": "30d",
        "yahoo_interval": "15m",
        "resample_from": None,
        "lookback_days_min": 20,
        "lookback_days_max": 30,
        "min_bars": 100,
        "max_bars": 3000,
        "freshness_hours": 48,
        "intraday_required": True,
        "vwap_supported": True,
    },
    "30m": {
        "yahoo_period": "60d",
        "yahoo_interval": "30m",
        "resample_from": None,
        "lookback_days_min": 30,
        "lookback_days_max": 60,
        "min_bars": 100,
        "max_bars": 3000,
        "freshness_hours": 48,
        "intraday_required": True,
        "vwap_supported": True,
    },
    "1h": {
        "yahoo_period": "90d",
        "yahoo_interval": "1h",
        "resample_from": None,
        "lookback_days_min": 60,
        "lookback_days_max": 90,
        "min_bars": 100,
        "max_bars": 2500,
        "freshness_hours": 72,
        "intraday_required": True,
        "vwap_supported": True,
    },
    "4h": {
        "yahoo_period": "180d",
        "yahoo_interval": "1h",
        "resample_from": "4h",
        "lookback_days_min": 90,
        "lookback_days_max": 180,
        "min_bars": 100,
        "max_bars": 1500,
        "freshness_hours": 72,
        "intraday_required": True,
        "vwap_supported": False,
    },
    "1D": {
        "yahoo_period": "2y",
        "yahoo_interval": "1d",
        "resample_from": None,
        "lookback_days_min": 365,
        "lookback_days_max": 730,
        "min_bars": 120,
        "max_bars": 800,
        "freshness_hours": 168,
        "intraday_required": False,
        "vwap_supported": False,
    },
    "1W": {
        "yahoo_period": "5y",
        "yahoo_interval": "1wk",
        "resample_from": None,
        "lookback_days_min": 1095,
        "lookback_days_max": 1825,
        "min_bars": 100,
        "max_bars": 400,
        "freshness_hours": 336,
        "intraday_required": False,
        "vwap_supported": False,
    },
    "1M": {
        "yahoo_period": "10y",
        "yahoo_interval": "1mo",
        "resample_from": None,
        "lookback_days_min": 1825,
        "lookback_days_max": 3650,
        "min_bars": 60,
        "max_bars": 150,
        "freshness_hours": 720,
        "intraday_required": False,
        "vwap_supported": False,
    },
}


def normalize_timeframe(tf: str) -> str:
    raw = tf.strip()
    aliases = {
        "1d": "1D",
        "1w": "1W",
        "1m_tf": "1M",
        "1mo": "1M",
        "45m": "15m",  # legacy chart-watcher alias
    }
    return aliases.get(raw.lower(), raw if raw in SUPPORTED_TIMEFRAMES else raw)


def get_timeframe_spec(timeframe: str) -> Optional[Dict[str, Any]]:
    return TIMEFRAME_SPECS.get(normalize_timeframe(timeframe))


def list_timeframes() -> List[Dict[str, Any]]:
    rows = []
    for tf in SUPPORTED_TIMEFRAMES:
        spec = TIMEFRAME_SPECS[tf]
        rows.append(
            {
                "timeframe": tf,
                "yahoo_period": spec["yahoo_period"],
                "yahoo_interval": spec["yahoo_interval"],
                "resample_from": spec["resample_from"],
                "min_bars": spec["min_bars"],
                "max_bars": spec["max_bars"],
                "freshness_hours": spec["freshness_hours"],
                "intraday_required": spec["intraday_required"],
                "vwap_supported": spec["vwap_supported"],
            }
        )
    return rows
