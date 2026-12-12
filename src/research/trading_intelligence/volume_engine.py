"""Volume confirmation engine."""

from __future__ import annotations

from typing import List

import pandas as pd

from .models import VolumeConfirmationResult
from .ohlcv_utils import last_scalar, normalize_ohlcv, ohlcv_series


def evaluate_volume(df: pd.DataFrame, ticker: str) -> VolumeConfirmationResult:
    if df is None or df.empty:
        return VolumeConfirmationResult(
            ticker=ticker,
            volume_score=0.0,
            breakout_volume_confirmed=False,
            accumulation_days=0,
            distribution_days=0,
            avg_volume_20d=None,
            breakout_volume_ratio=None,
            failed_conditions=["missing_ohlcv_data"],
        )

    df = normalize_ohlcv(df)
    close = ohlcv_series(df, "Close")
    volume = ohlcv_series(df, "Volume")
    if close.empty or volume.empty:
        return VolumeConfirmationResult(
            ticker=ticker,
            volume_score=0.0,
            breakout_volume_confirmed=False,
            accumulation_days=0,
            distribution_days=0,
            avg_volume_20d=None,
            breakout_volume_ratio=None,
            failed_conditions=["missing_ohlcv_data"],
        )

    avg20 = float(volume.tail(20).mean()) if len(volume) >= 20 else float(volume.mean())
    current_volume = last_scalar(volume) or 0.0
    ratio = (current_volume / avg20) if avg20 > 0 else 0.0

    close_diff = close.diff()
    high_volume = volume > avg20
    accumulation_days = int(((close_diff > 0) & high_volume).tail(20).sum())
    distribution_days = int(((close_diff < 0) & high_volume).tail(20).sum())
    breakout_confirmed = ratio >= 1.5

    failed: List[str] = []
    if not breakout_confirmed:
        failed.append("breakout_volume_not_confirmed")

    score = 50.0
    score += min(ratio, 2.0) * 20.0
    score += min(accumulation_days, 10) * 3.0
    score -= min(distribution_days, 10) * 3.0
    score = max(0.0, min(100.0, score))

    return VolumeConfirmationResult(
        ticker=ticker,
        volume_score=round(score, 1),
        breakout_volume_confirmed=breakout_confirmed,
        accumulation_days=accumulation_days,
        distribution_days=distribution_days,
        avg_volume_20d=round(avg20, 2),
        breakout_volume_ratio=round(ratio, 3),
        failed_conditions=failed,
    )
