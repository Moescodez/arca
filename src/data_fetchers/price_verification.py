"""
Yahoo OHLCV normalization and price source verification (Phase 12.5).

Policy: use yfinance ``auto_adjust=True`` so Open/High/Low/Close share one
split/dividend-adjusted basis. ``current_price`` = latest adjusted Close.
Do not mix raw Close with adjusted highs/lows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

# Canonical label written to journal / watchlist JSON.
PRICE_SOURCE_ADJUSTED_CLOSE = "yahoo_auto_adjust_close"
OHLCV_ADJUSTMENT_POLICY = "yfinance_auto_adjust_true"


@dataclass
class PriceDebugSnapshot:
    ticker: str
    latest_open: Optional[float] = None
    latest_high: Optional[float] = None
    latest_low: Optional[float] = None
    latest_close: Optional[float] = None
    latest_adj_close: Optional[float] = None
    latest_volume: Optional[float] = None
    last_candle_date: Optional[str] = None
    regular_market_price: Optional[float] = None
    fast_info_last_price: Optional[float] = None
    quote_source: Optional[str] = None
    chosen_current_price: Optional[float] = None
    price_source: str = PRICE_SOURCE_ADJUSTED_CLOSE
    ohlcv_adjustment_policy: str = OHLCV_ADJUSTMENT_POLICY
    raw_close: Optional[float] = None
    close_vs_adj_close_pct: Optional[float] = None
    indicator_price: Optional[float] = None
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "latest_open": self.latest_open,
            "latest_high": self.latest_high,
            "latest_low": self.latest_low,
            "latest_close": self.latest_close,
            "latest_adj_close": self.latest_adj_close,
            "latest_volume": self.latest_volume,
            "last_candle_date": self.last_candle_date,
            "regular_market_price": self.regular_market_price,
            "fast_info_last_price": self.fast_info_last_price,
            "quote_source": self.quote_source,
            "chosen_current_price": self.chosen_current_price,
            "price_source": self.price_source,
            "ohlcv_adjustment_policy": self.ohlcv_adjustment_policy,
            "raw_close": self.raw_close,
            "close_vs_adj_close_pct": self.close_vs_adj_close_pct,
            "indicator_price": self.indicator_price,
            "notes": list(self.notes),
        }


def flatten_yahoo_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten yfinance MultiIndex columns to OHLCV names."""
    if df is None or df.empty:
        return df
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = [str(col[0]).strip() for col in out.columns]
    else:
        out.columns = [str(col).strip() for col in out.columns]

    rename_map = {}
    for col in out.columns:
        lower = col.lower().replace("_", " ")
        if lower in ("adj close", "adjclose"):
            rename_map[col] = "Adj Close"
        elif lower == "open":
            rename_map[col] = "Open"
        elif lower == "high":
            rename_map[col] = "High"
        elif lower == "low":
            rename_map[col] = "Low"
        elif lower == "close":
            rename_map[col] = "Close"
        elif lower == "volume":
            rename_map[col] = "Volume"
    if rename_map:
        out = out.rename(columns=rename_map)
    return out


def normalize_trading_ohlcv(df: pd.DataFrame, *, auto_adjust: bool) -> pd.DataFrame:
    """
    Normalize Yahoo OHLCV for indicator + gate use.

    When ``auto_adjust=True``, ``Close`` is the split/dividend-adjusted series.
    Drop redundant ``Adj Close`` to avoid mixing policies.
    """
    if df is None or df.empty:
        return df

    out = flatten_yahoo_columns(df)
    policy = OHLCV_ADJUSTMENT_POLICY if auto_adjust else "yfinance_auto_adjust_false"
    source = PRICE_SOURCE_ADJUSTED_CLOSE if auto_adjust else "yahoo_raw_close_requires_adj"

    if auto_adjust and "Adj Close" in out.columns:
        out = out.drop(columns=["Adj Close"])

    out.attrs["ohlcv_adjustment"] = policy
    out.attrs["price_source"] = source
    return out


def normalize_raw_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten raw Yahoo OHLCV for debug comparison (Close + Adj Close preserved)."""
    if df is None or df.empty:
        return df
    out = flatten_yahoo_columns(df)
    out.attrs["ohlcv_adjustment"] = "yfinance_auto_adjust_false_debug"
    out.attrs["price_source"] = "yahoo_raw_debug"
    return out


def latest_bar_fields(df: pd.DataFrame) -> Dict[str, Optional[float]]:
    if df is None or df.empty:
        return {}
    latest = df.iloc[-1]
    return {
        "Open": _safe_float(latest.get("Open")),
        "High": _safe_float(latest.get("High")),
        "Low": _safe_float(latest.get("Low")),
        "Close": _safe_float(latest.get("Close")),
        "Adj Close": _safe_float(latest.get("Adj Close")),
        "Volume": _safe_float(latest.get("Volume")),
        "date": str(df.index[-1])[:10],
    }


def resolve_current_price(df: pd.DataFrame) -> Tuple[Optional[float], str]:
    """Return (price, source) from normalized trading OHLCV."""
    if df is None or df.empty or "Close" not in df.columns:
        return None, "missing"
    price = _safe_float(df["Close"].iloc[-1])
    source = str(df.attrs.get("price_source", PRICE_SOURCE_ADJUSTED_CLOSE))
    return price, source


def detect_mixed_adjustment(latest_close: Optional[float], latest_adj: Optional[float]) -> Optional[float]:
    """Return % difference when both raw Close and Adj Close exist."""
    if latest_close is None or latest_adj is None or latest_close <= 0:
        return None
    return round(abs(latest_close - latest_adj) / latest_close * 100, 4)


def format_price_debug(snapshot: PriceDebugSnapshot) -> str:
    lines = [
        f"{'=' * 60}",
        f"PRICE DEBUG — {snapshot.ticker}",
        f"{'=' * 60}",
        f"Last candle date:     {snapshot.last_candle_date or 'N/A'}",
        f"OHLCV policy:         {snapshot.ohlcv_adjustment_policy}",
        f"Latest Open:          {snapshot.latest_open}",
        f"Latest High:          {snapshot.latest_high}",
        f"Latest Low:           {snapshot.latest_low}",
        f"Latest Close:         {snapshot.latest_close}",
        f"Latest Adj Close:     {snapshot.latest_adj_close or 'N/A'}",
        f"Raw Close (unadj):    {snapshot.raw_close or 'N/A'}",
        f"Close vs Adj Close:   {snapshot.close_vs_adj_close_pct or 'N/A'}%",
        f"Latest Volume:        {snapshot.latest_volume}",
        f"fast_info last:       {snapshot.fast_info_last_price or 'N/A'}",
        f"regularMarketPrice:   {snapshot.regular_market_price or 'N/A'}",
        f"Quote source:         {snapshot.quote_source or 'N/A'}",
        f"Indicator price:      {snapshot.indicator_price}",
        f"Chosen current_price: {snapshot.chosen_current_price}",
        f"price_source:         {snapshot.price_source}",
    ]
    for note in snapshot.notes:
        lines.append(f"Note: {note}")
    lines.append(f"{'=' * 60}")
    return "\n".join(lines)


def _safe_float(value) -> Optional[float]:
    try:
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
