"""Trend analysis engine for Stage 2 style screening."""

from __future__ import annotations

from typing import Dict, List, Optional

import pandas as pd

from .models import TrendAnalysisResult
from .ohlcv_utils import last_scalar, normalize_ohlcv, ohlcv_series


def _safe_last(series: pd.Series) -> Optional[float]:
    return last_scalar(series)


def evaluate_trend(df: pd.DataFrame, ticker: str) -> TrendAnalysisResult:
    failed: List[str] = []
    conditions: Dict[str, bool] = {}

    if df is None or df.empty:
        failed.append("missing_close_data")
        return TrendAnalysisResult(
            ticker=ticker,
            trend_score=0.0,
            is_stage_2=False,
            failed_conditions=failed,
            condition_results={"has_data": False},
            price=0.0,
            sma_50=None,
            sma_150=None,
            sma_200=None,
            sma_200_slope_20d=None,
            above_52w_low_pct=None,
            from_52w_high_pct=None,
        )

    df = normalize_ohlcv(df)
    close = ohlcv_series(df, "Close")
    if close.empty:
        failed.append("missing_close_data")
        return TrendAnalysisResult(
            ticker=ticker,
            trend_score=0.0,
            is_stage_2=False,
            failed_conditions=failed,
            condition_results={"has_data": False},
            price=0.0,
            sma_50=None,
            sma_150=None,
            sma_200=None,
            sma_200_slope_20d=None,
            above_52w_low_pct=None,
            from_52w_high_pct=None,
        )

    price = float(close.iloc[-1])
    sma_50 = _safe_last(close.rolling(50).mean())
    sma_150 = _safe_last(close.rolling(150).mean())
    sma_200_series = close.rolling(200).mean()
    sma_200 = _safe_last(sma_200_series)

    slope_20d = None
    slope_positive = False
    if len(sma_200_series.dropna()) >= 20:
        s200 = sma_200_series.dropna()
        past = float(s200.iloc[-20])
        now = float(s200.iloc[-1])
        slope_20d = now - past
        slope_positive = slope_20d > 0

    window_52w = close.tail(252)
    low_52w = float(window_52w.min()) if not window_52w.empty else price
    high_52w = float(window_52w.max()) if not window_52w.empty else price
    above_52w_low_pct = ((price - low_52w) / low_52w * 100.0) if low_52w > 0 else None
    from_52w_high_pct = ((high_52w - price) / high_52w * 100.0) if high_52w > 0 else None

    cond_price_above_smas = bool(
        sma_50 is not None and sma_150 is not None and sma_200 is not None and price > sma_50 and price > sma_150 and price > sma_200
    )
    cond_sma_stack = bool(sma_50 is not None and sma_150 is not None and sma_200 is not None and sma_50 > sma_150 > sma_200)
    cond_sma_200_slope = slope_positive
    cond_above_52w_low = bool(above_52w_low_pct is not None and above_52w_low_pct >= 30.0)
    cond_within_52w_high = bool(from_52w_high_pct is not None and from_52w_high_pct <= 25.0)

    conditions = {
        "price_above_sma50_150_200": cond_price_above_smas,
        "sma50_above_sma150_above_sma200": cond_sma_stack,
        "sma200_slope_positive_20d": cond_sma_200_slope,
        "price_at_least_30pct_above_52w_low": cond_above_52w_low,
        "price_within_25pct_of_52w_high": cond_within_52w_high,
    }

    failed = [k for k, v in conditions.items() if not v]
    passed = sum(1 for v in conditions.values() if v)
    trend_score = round((passed / max(len(conditions), 1)) * 100.0, 1)

    return TrendAnalysisResult(
        ticker=ticker,
        trend_score=trend_score,
        is_stage_2=passed == len(conditions),
        failed_conditions=failed,
        condition_results=conditions,
        price=round(price, 4),
        sma_50=round(sma_50, 4) if sma_50 is not None else None,
        sma_150=round(sma_150, 4) if sma_150 is not None else None,
        sma_200=round(sma_200, 4) if sma_200 is not None else None,
        sma_200_slope_20d=round(slope_20d, 6) if slope_20d is not None else None,
        above_52w_low_pct=round(above_52w_low_pct, 2) if above_52w_low_pct is not None else None,
        from_52w_high_pct=round(from_52w_high_pct, 2) if from_52w_high_pct is not None else None,
    )
