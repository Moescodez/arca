"""Structural quality checks for MGC minute bars. Counts and geometry only; no outcome is computed.

Mirrors ``futures_data_audit.validate_futures_bars`` (which is limited to index products) for MGC.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.backtest.gold.contracts import OUTRIGHT
from src.backtest.gold.sessions import ET, WINDOW_FIRST_MINUTE, WINDOW_LAST_MINUTE, WINDOW_MINUTES
from src.backtest.gold.specs import PRODUCT

REQUIRED = ("open", "high", "low", "close", "volume", "window_start", "session_end_date", "ticker")


def validate_bars(frame: pd.DataFrame, ticker: str) -> dict[str, Any]:
    errors: list[str] = []
    if not OUTRIGHT.fullmatch(ticker):
        errors.append("exact_outright_ticker_required")
    if frame is None or frame.empty:
        return {"admitted": False, "errors": errors + ["empty_data"], "rows": 0}
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        return {"admitted": False, "errors": errors + ["missing_fields:" + ",".join(missing)], "rows": len(frame)}
    ts = pd.to_datetime(frame["window_start"], unit="ns", utc=True, errors="coerce")
    if ts.isna().any():
        errors.append("invalid_timestamp")
    if not ts.is_monotonic_increasing or ts.duplicated().any():
        errors.append("unordered_or_duplicate_timestamps")
    if (ts.dt.second != 0).any():
        errors.append("non_minute_timestamp")
    if set(frame["ticker"].astype(str)) != {ticker}:
        errors.append("mixed_or_wrong_contract")
    num = frame[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    if num.isna().any().any():
        errors.append("non_numeric_ohlcv")
    else:
        px = num[["open", "high", "low", "close"]]
        if (px <= 0).any().any() or (num.volume < 0).any():
            errors.append("nonpositive_price_or_negative_volume")
        if ((num.high < px.max(axis=1)) | (num.low > px.min(axis=1))).any():
            errors.append("invalid_ohlc_geometry")
        ticks = px / PRODUCT["tick"]
        if ((ticks - ticks.round()).abs() > 1e-6).any().any():
            errors.append("off_tick_price")
    if frame["session_end_date"].isna().any():
        errors.append("missing_session_end_date")
    return {"admitted": not errors, "errors": errors, "rows": int(len(frame)),
            "first_utc": ts.min().isoformat() if len(ts) else None, "last_utc": ts.max().isoformat() if len(ts) else None}


def session_coverage(frame: pd.DataFrame) -> pd.DataFrame:
    """Per session: total minutes, minutes inside the 09:30-15:59 ET window, and zero-volume minutes."""
    ts = pd.to_datetime(frame["window_start"], unit="ns", utc=True).dt.tz_convert(ET)
    minute = ts.dt.hour * 60 + ts.dt.minute
    in_window = (minute >= WINDOW_FIRST_MINUTE) & (minute <= WINDOW_LAST_MINUTE) & (ts.dt.strftime("%Y-%m-%d") == frame["session_end_date"].astype(str))
    out = pd.DataFrame({"session": frame["session_end_date"].astype(str), "in_window": in_window,
                        "zero_volume": pd.to_numeric(frame["volume"]) == 0, "volume": pd.to_numeric(frame["volume"])})
    grouped = out.groupby("session")
    return pd.DataFrame({"minutes": grouped.size(), "window_minutes": grouped.in_window.sum(),
                         "zero_volume_minutes": grouped.zero_volume.sum(), "volume": grouped.volume.sum()}).reset_index().assign(
        window_complete=lambda d: d.window_minutes == WINDOW_MINUTES)
