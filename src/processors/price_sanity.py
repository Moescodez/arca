"""
Price and OHLCV sanity gate (Phase 9).

Validates market data before setup grades are trusted for decision-support.
Does not change strategy/rules.md grading logic — overlays bad data in output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Literal, Optional

import numpy as np
import pandas as pd

from configs.data_policy import STALE_BAR_WARN_DAYS
from src.data_fetchers.price_verification import (
    PRICE_SOURCE_ADJUSTED_CLOSE,
    detect_mixed_adjustment,
    resolve_current_price,
)
from src.processors.indicators import IndicatorSnapshot

GateStatus = Literal["OK", "WARNING", "BAD_DATA"]

# Yahoo/yfinance trading OHLCV uses auto_adjust=True; Close is split/dividend adjusted.
PRICE_SOURCE = PRICE_SOURCE_ADJUSTED_CLOSE

CLOSE_MATCH_WARN_PCT = 0.5
CLOSE_MATCH_BAD_PCT = 5.0
OHLC_RANGE_LOOKBACK = 20
OHLC_RANGE_WARN_PCT = 5.0
OHLC_RANGE_BAD_PCT = 15.0
STALE_DAYS_WARN = STALE_BAR_WARN_DAYS
LATEST_BAR_OHLC_TOLERANCE_PCT = 1.0

# Invalidation distance thresholds — used by risk gate only (Phase 10.5)
INVALIDATION_RISK_WARN_PCT = 15.0
INVALIDATION_RISK_BAD_PCT = 25.0


@dataclass
class PriceGateResult:
    status: GateStatus = "OK"
    warnings: List[str] = field(default_factory=list)
    price_source: str = PRICE_SOURCE
    latest_close: Optional[float] = None
    current_price: Optional[float] = None
    latest_high: Optional[float] = None
    latest_low: Optional[float] = None
    latest_volume: Optional[float] = None
    close_price_delta_pct: Optional[float] = None
    latest_bar_date: Optional[str] = None
    ohlcv_adjustment_policy: Optional[str] = None
    raw_close: Optional[float] = None
    adj_close: Optional[float] = None
    regular_market_price: Optional[float] = None

    def add_warning(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)
        if self.status == "OK":
            self.status = "WARNING"

    def mark_bad(self, message: str) -> None:
        self.add_warning(message)
        self.status = "BAD_DATA"


def _safe_float(value) -> Optional[float]:
    try:
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _bar_age_days(df: pd.DataFrame) -> Optional[int]:
    if df is None or df.empty:
        return None
    try:
        last = df.index[-1]
        if hasattr(last, "to_pydatetime"):
            last = last.to_pydatetime()
        if getattr(last, "tzinfo", None):
            last = last.replace(tzinfo=None)
        return (datetime.now() - last).days
    except Exception:
        return None


def validate_ticker_price(
    df: pd.DataFrame,
    indicators: IndicatorSnapshot,
    *,
    ticker: str = "",
    quote_price: Optional[float] = None,
    quote_source: Optional[str] = None,
) -> PriceGateResult:
    """
    Validate OHLCV and current price before trusting grades.

    ``current_price`` must match latest adjusted ``Close`` from the same OHLCV frame.
    """
    gate = PriceGateResult()
    symbol = ticker or indicators.ticker
    resolved: Optional[float] = None

    if df is not None and not df.empty:
        gate.ohlcv_adjustment_policy = df.attrs.get("ohlcv_adjustment")
        resolved, resolved_source = resolve_current_price(df)
        if resolved is not None:
            gate.price_source = resolved_source
        else:
            gate.price_source = str(df.attrs.get("price_source", PRICE_SOURCE))

    if df is None or df.empty:
        gate.mark_bad(f"{symbol}: no OHLCV data")
        return gate

    if len(df) < 2:
        gate.mark_bad(f"{symbol}: insufficient OHLCV history")

    required_cols = ("Open", "High", "Low", "Close")
    for col in required_cols:
        if col not in df.columns:
            gate.mark_bad(f"{symbol}: missing OHLC column {col}")
            return gate

    latest = df.iloc[-1]
    latest_close = _safe_float(latest["Close"])
    latest_adj = _safe_float(latest.get("Adj Close"))
    latest_high = _safe_float(latest["High"])
    latest_low = _safe_float(latest["Low"])
    latest_open = _safe_float(latest.get("Open"))
    latest_volume = _safe_float(latest.get("Volume", 0))

    gate.latest_close = latest_close
    gate.raw_close = latest_close if "Adj Close" in df.columns else None
    gate.adj_close = latest_adj
    gate.current_price = _safe_float(indicators.price)
    gate.latest_high = latest_high
    gate.latest_low = latest_low
    gate.latest_volume = latest_volume
    gate.latest_bar_date = str(df.index[-1])[:10]

    if gate.current_price is None or gate.current_price <= 0:
        gate.mark_bad(f"{symbol}: current price missing or non-positive")
        return gate

    if latest_close is None or latest_close <= 0:
        gate.mark_bad(f"{symbol}: latest close missing or non-positive")
        return gate

    if latest_high is None or latest_low is None or latest_high < latest_low:
        gate.mark_bad(f"{symbol}: latest high/low invalid")
        return gate

    if latest_volume is None or latest_volume < 0:
        gate.mark_bad(f"{symbol}: latest volume missing or negative")

    if any(v is None for v in (latest_open, latest_high, latest_low, latest_close)):
        gate.mark_bad(f"{symbol}: latest OHLC contains null values")

    if "Adj Close" in df.columns and latest_adj is not None and latest_close is not None:
        mix_pct = detect_mixed_adjustment(latest_close, latest_adj)
        if mix_pct is not None and mix_pct > 0.5:
            gate.mark_bad(
                f"{symbol}: mixed adjustment detected — Close {latest_close:.2f} vs "
                f"Adj Close {latest_adj:.2f} ({mix_pct:.2f}%)"
            )

    if resolved is not None and gate.current_price is not None:
        scale_ratio = gate.current_price / resolved if resolved else None
        if scale_ratio is not None and (scale_ratio >= 1.99 or scale_ratio <= 0.51):
            gate.mark_bad(
                f"{symbol}: suspicious price scaling — indicator {gate.current_price:.2f} "
                f"vs OHLCV close {resolved:.2f} (ratio {scale_ratio:.2f})"
            )

    # Adjusted close is the intentional price basis (documented in price_source).
    delta_pct = abs(gate.current_price - latest_close) / latest_close * 100
    gate.close_price_delta_pct = round(delta_pct, 4)
    age_days = _bar_age_days(df)
    from src.utils.market_session import get_market_session, is_daily_bar_current

    bar_stale = bool(gate.latest_bar_date) and not is_daily_bar_current(gate.latest_bar_date)
    session_live = get_market_session().prefer_live_quotes
    intraday_band = (
        latest_high is not None
        and latest_low is not None
        and gate.current_price >= latest_low * (1 - LATEST_BAR_OHLC_TOLERANCE_PCT / 100)
        and gate.current_price <= latest_high * (1 + LATEST_BAR_OHLC_TOLERANCE_PCT / 100)
    )
    close_mismatch_intraday = delta_pct > CLOSE_MATCH_WARN_PCT and intraday_band and (
        age_days is None or age_days <= 3
    )
    stale_bar_live = session_live and bar_stale and quote_price and quote_price > 0
    if delta_pct > CLOSE_MATCH_BAD_PCT:
        if close_mismatch_intraday:
            gate.add_warning(
                f"{symbol}: intraday price vs prior close mismatch "
                f"({gate.current_price:.2f} vs {latest_close:.2f}, {delta_pct:.2f}%) — within latest bar range"
            )
        elif stale_bar_live:
            gate.add_warning(
                f"{symbol}: live price vs prior session close "
                f"({gate.current_price:.2f} vs {latest_close:.2f}, {delta_pct:.2f}%) — daily bar not yet updated"
            )
        else:
            gate.mark_bad(
                f"{symbol}: current price does not match latest close "
                f"({gate.current_price:.2f} vs {latest_close:.2f}, {delta_pct:.2f}%)"
            )
    elif delta_pct > CLOSE_MATCH_WARN_PCT:
        if stale_bar_live:
            gate.add_warning(
                f"{symbol}: live price vs prior session close "
                f"({gate.current_price:.2f} vs {latest_close:.2f}, {delta_pct:.2f}%) — daily bar not yet updated"
            )
        else:
            gate.add_warning(
                f"{symbol}: current price does not match latest close "
                f"({gate.current_price:.2f} vs {latest_close:.2f}, {delta_pct:.2f}%)"
            )

    if quote_price is not None and latest_close and latest_close > 0:
        gate.regular_market_price = quote_price
        quote_delta = abs(quote_price - latest_close) / latest_close * 100
        if quote_delta > CLOSE_MATCH_BAD_PCT:
            gate.add_warning(
                f"{symbol}: live quote ({quote_source or 'yahoo'}) "
                f"{quote_price:.2f} differs from latest close {latest_close:.2f} ({quote_delta:.2f}%)"
            )
        elif quote_delta > CLOSE_MATCH_WARN_PCT:
            gate.add_warning(
                f"{symbol}: live quote {quote_price:.2f} vs close {latest_close:.2f} ({quote_delta:.2f}%)"
            )

    # Latest bar internal consistency
    if gate.current_price > latest_high * (1 + LATEST_BAR_OHLC_TOLERANCE_PCT / 100):
        gate.add_warning(
            f"{symbol}: current price above latest bar high "
            f"({gate.current_price:.2f} > {latest_high:.2f})"
        )
    if gate.current_price < latest_low * (1 - LATEST_BAR_OHLC_TOLERANCE_PCT / 100):
        gate.add_warning(
            f"{symbol}: current price below latest bar low "
            f"({gate.current_price:.2f} < {latest_low:.2f})"
        )

    # Recent range check (20 bars)
    lookback = df.tail(OHLC_RANGE_LOOKBACK)
    range_high = float(lookback["High"].max())
    range_low = float(lookback["Low"].min())
    if range_low > 0:
        if gate.current_price > range_high:
            above_pct = (gate.current_price - range_high) / range_low * 100
            if above_pct > OHLC_RANGE_BAD_PCT:
                gate.mark_bad(
                    f"{symbol}: price {above_pct:.1f}% above {OHLC_RANGE_LOOKBACK}-bar high"
                )
            elif above_pct > OHLC_RANGE_WARN_PCT:
                gate.add_warning(
                    f"{symbol}: price {above_pct:.1f}% above recent range high"
                )
        elif gate.current_price < range_low:
            below_pct = (range_low - gate.current_price) / range_low * 100
            if below_pct > OHLC_RANGE_BAD_PCT:
                gate.mark_bad(
                    f"{symbol}: price {below_pct:.1f}% below {OHLC_RANGE_LOOKBACK}-bar low"
                )
            elif below_pct > OHLC_RANGE_WARN_PCT:
                gate.add_warning(
                    f"{symbol}: price {below_pct:.1f}% below recent range low"
                )

    age_days = _bar_age_days(df)
    if age_days is not None and age_days > STALE_DAYS_WARN:
        gate.add_warning(f"{symbol}: latest bar is {age_days} days old (stale)")

    if indicators.date == "N/A":
        gate.mark_bad(f"{symbol}: indicator snapshot has no valid date")

    return gate


def invalidation_distance_pct(
    current_price: Optional[float],
    invalidation_level: Optional[float],
) -> Optional[float]:
    """Calculate invalidation distance percent (risk gate helper)."""
    if current_price is None or current_price <= 0 or invalidation_level is None:
        return None
    return round(abs(current_price - invalidation_level) / current_price * 100, 2)


def apply_price_gate_to_record(record: dict, gate: PriceGateResult) -> dict:
    """
    Attach gate fields and block A/B signals when data is not trustworthy.
    """
    record["data_status"] = gate.status
    record["data_warnings"] = list(gate.warnings)
    record["price_source"] = gate.price_source
    record["latest_close"] = gate.latest_close
    record["current_price"] = gate.current_price
    record["close_price_delta_pct"] = gate.close_price_delta_pct
    record["latest_bar_date"] = gate.latest_bar_date
    record["ohlcv_adjustment_policy"] = gate.ohlcv_adjustment_policy
    if gate.adj_close is not None:
        record["adj_close"] = gate.adj_close
    if gate.raw_close is not None:
        record["raw_close"] = gate.raw_close
    if gate.regular_market_price is not None:
        record["regular_market_price"] = gate.regular_market_price

    if gate.status == "BAD_DATA":
        original = record.get("setup_label")
        if original in ("A", "B"):
            record["setup_label"] = "No Trade"
            record["decision"] = "avoid"
            record["trade_bias"] = "watch"
            record["data_grade_blocked"] = True
            record["rules_grade_before_data_gate"] = original
        record["reason"] = (
            f"Data gate BAD_DATA — grade not trusted; {'; '.join(gate.warnings)}; "
            + record.get("reason", "")
        ).strip("; ")

    elif gate.status == "WARNING" and record.get("setup_label") in ("A", "B"):
        record["data_grade_blocked"] = False
        record["reason"] = (
            f"Data warning — verify prices; {'; '.join(gate.warnings)}; "
            + record.get("reason", "")
        ).strip("; ")

    return record
