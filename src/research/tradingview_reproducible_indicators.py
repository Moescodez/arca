"""Causal, vendor-independent counterparts for observable TradingView studies.

These functions reproduce documented indicator definitions only.  They do not
claim to reproduce protected/custom Pine scripts such as X Trend or AOI.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def session_vwap(frame: pd.DataFrame, session_key: pd.Series | None = None) -> pd.Series:
    """Cumulative typical-price VWAP, reset for each supplied session key."""
    typical = (frame["high"] + frame["low"] + frame["close"]) / 3.0
    volume = frame["volume"].astype(float)
    keys = session_key if session_key is not None else pd.Series(frame.index.date, index=frame.index)
    numerator = (typical * volume).groupby(keys, sort=False).cumsum()
    denominator = volume.groupby(keys, sort=False).cumsum()
    return numerator / denominator.replace(0.0, np.nan)


def sma_close(frame: pd.DataFrame, length: int = 20) -> pd.Series:
    """Close-price simple moving average with a complete warm-up window."""
    return frame["close"].astype(float).rolling(length, min_periods=length).mean()


def wilder_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    """Wilder RSI using the SMA-seeded recursive moving average.

    This matches the documented RMA initialization used by TradingView's
    standard RSI, subject to identical source bars and price adjustments.
    """
    delta = close.astype(float).diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = pd.Series(np.nan, index=close.index, dtype=float)
    avg_loss = pd.Series(np.nan, index=close.index, dtype=float)
    if len(close) <= length:
        return avg_gain
    avg_gain.iloc[length] = float(gain.iloc[1:length + 1].mean())
    avg_loss.iloc[length] = float(loss.iloc[1:length + 1].mean())
    for position in range(length + 1, len(close)):
        avg_gain.iloc[position] = (avg_gain.iloc[position - 1] * (length - 1) + gain.iloc[position]) / length
        avg_loss.iloc[position] = (avg_loss.iloc[position - 1] * (length - 1) + loss.iloc[position]) / length
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    result = 100.0 - 100.0 / (1.0 + rs)
    return result.where(avg_loss.ne(0), 100.0)


def relative_volume_by_clock(
    frame: pd.DataFrame,
    session_key: pd.Series,
    clock_key: pd.Series,
    lookback_sessions: int = 20,
) -> pd.Series:
    """Volume divided by the prior-session median for the same clock slot.

    The current session is shifted out before rolling, preventing look-ahead.
    """
    work = pd.DataFrame({"volume": frame["volume"].astype(float), "session": session_key, "clock": clock_key})
    baseline = pd.Series(np.nan, index=frame.index, dtype=float)
    for _, positions in work.groupby("clock", sort=False).groups.items():
        # Input order is chronological; session identifiers are labels and may
        # not sort lexically in time (for example d10 before d2).
        ordered = work.loc[positions]
        values = ordered.groupby("session", sort=False)["volume"].sum()
        med = values.shift(1).rolling(lookback_sessions, min_periods=lookback_sessions).median()
        baseline.loc[ordered.index] = ordered["session"].map(med)
    return frame["volume"].astype(float) / baseline


def confirmed_rsi_divergence(
    frame: pd.DataFrame,
    length: int = 14,
    left: int = 2,
    right: int = 2,
) -> pd.DataFrame:
    """Confirmed pivot divergence; signals are emitted only after right bars.

    This is a deterministic research definition, not a clone of the observed
    TradingView script whose Pine source was not accessible.
    """
    rsi = wilder_rsi(frame["close"], length)
    lows, highs = frame["low"].astype(float), frame["high"].astype(float)
    out = pd.DataFrame(False, index=frame.index, columns=["bullish", "bearish"])
    prior_low = prior_high = None
    for pivot in range(left, len(frame) - right):
        lo_window = lows.iloc[pivot - left:pivot + right + 1]
        hi_window = highs.iloc[pivot - left:pivot + right + 1]
        confirm = pivot + right
        if lows.iloc[pivot] == lo_window.min() and rsi.notna().iloc[pivot]:
            if prior_low is not None and lows.iloc[pivot] < lows.iloc[prior_low] and rsi.iloc[pivot] > rsi.iloc[prior_low]:
                out.iloc[confirm, out.columns.get_loc("bullish")] = True
            prior_low = pivot
        if highs.iloc[pivot] == hi_window.max() and rsi.notna().iloc[pivot]:
            if prior_high is not None and highs.iloc[pivot] > highs.iloc[prior_high] and rsi.iloc[pivot] < rsi.iloc[prior_high]:
                out.iloc[confirm, out.columns.get_loc("bearish")] = True
            prior_high = pivot
    out["rsi"] = rsi
    return out


def confirmed_pivot_zones(frame: pd.DataFrame, left: int = 2, right: int = 2) -> pd.DataFrame:
    """Causally confirmed support/resistance observations."""
    rows: list[dict[str, object]] = []
    for pivot in range(left, len(frame) - right):
        window = frame.iloc[pivot - left:pivot + right + 1]
        if frame["low"].iloc[pivot] == window["low"].min():
            rows.append({"pivot_time": frame.index[pivot], "confirmed_time": frame.index[pivot + right],
                         "kind": "support", "price": float(frame["low"].iloc[pivot])})
        if frame["high"].iloc[pivot] == window["high"].max():
            rows.append({"pivot_time": frame.index[pivot], "confirmed_time": frame.index[pivot + right],
                         "kind": "resistance", "price": float(frame["high"].iloc[pivot])})
    return pd.DataFrame(rows, columns=["pivot_time", "confirmed_time", "kind", "price"])
