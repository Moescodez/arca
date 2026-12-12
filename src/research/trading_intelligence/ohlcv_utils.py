"""OHLCV normalization helpers for Trading Intelligence engines."""

from __future__ import annotations

import pandas as pd

from src.data_fetchers.price_verification import flatten_yahoo_columns


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten yfinance MultiIndex columns to standard OHLCV names."""
    if df is None or df.empty:
        return df
    return flatten_yahoo_columns(df)


def ohlcv_series(df: pd.DataFrame, column: str) -> pd.Series:
    """Return a 1-D numeric series for an OHLCV column (handles MultiIndex quirks)."""
    flat = normalize_ohlcv(df)
    if flat is None or flat.empty or column not in flat.columns:
        return pd.Series(dtype=float)

    values = flat[column]
    if isinstance(values, pd.DataFrame):
        values = values.iloc[:, 0]
    return pd.to_numeric(values, errors="coerce").dropna()


def last_scalar(value: pd.Series | float | int | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, pd.Series):
        if value.empty:
            return None
        value = value.iloc[-1]
    if isinstance(value, pd.Series):
        value = value.iloc[0]
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
