"""Relative strength engine for watchlist ranking."""

from __future__ import annotations

from typing import Dict, List, Optional

import pandas as pd

from .models import RelativeStrengthResult
from .ohlcv_utils import last_scalar

RETURN_WINDOWS = {"3m": 63, "6m": 126, "12m": 252}
RETURN_WEIGHTS = {"3m": 0.40, "6m": 0.30, "12m": 0.30}


def compute_weighted_return(close: pd.Series) -> tuple[float, Dict[str, Optional[float]], List[str]]:
    returns: Dict[str, Optional[float]] = {"3m": None, "6m": None, "12m": None}
    failed: List[str] = []
    score = 0.0
    weight_sum = 0.0

    if close is None or close.empty:
        return 0.0, returns, ["missing_close_data"]

    current = last_scalar(close)
    if current is None:
        return 0.0, returns, ["missing_close_data"]
    for label, lookback in RETURN_WINDOWS.items():
        if len(close) > lookback:
            base = last_scalar(close.iloc[-(lookback + 1)])
            if base is None:
                failed.append(f"missing_{label}_history")
                continue
            ret = ((current - base) / base) * 100.0 if base > 0 else 0.0
            returns[label] = ret
            score += ret * RETURN_WEIGHTS[label]
            weight_sum += RETURN_WEIGHTS[label]
        else:
            failed.append(f"missing_{label}_history")

    weighted = score / weight_sum if weight_sum > 0 else 0.0
    return weighted, returns, failed


def normalize_weighted_returns(weighted_returns: Dict[str, float]) -> Dict[str, float]:
    if not weighted_returns:
        return {}
    vals = list(weighted_returns.values())
    lo = min(vals)
    hi = max(vals)
    if hi == lo:
        return {k: 50.0 for k in weighted_returns}
    return {k: round(((v - lo) / (hi - lo)) * 100.0, 1) for k, v in weighted_returns.items()}


def evaluate_relative_strength(
    ticker: str,
    weighted_returns: Dict[str, float],
    detailed_returns: Dict[str, Dict[str, Optional[float]]],
    failed_by_ticker: Optional[Dict[str, List[str]]] = None,
) -> RelativeStrengthResult:
    if ticker not in weighted_returns:
        return RelativeStrengthResult(
            ticker=ticker,
            relative_strength_score=0.0,
            rank=0,
            percentile=0.0,
            return_3m_pct=None,
            return_6m_pct=None,
            return_12m_pct=None,
            weighted_return_pct=0.0,
            failed_conditions=["missing_weighted_return"],
        )

    sorted_items = sorted(weighted_returns.items(), key=lambda x: x[1], reverse=True)
    rank = next((i + 1 for i, (sym, _) in enumerate(sorted_items) if sym == ticker), 0)
    count = len(sorted_items)
    percentile = round(((count - rank) / max(count - 1, 1)) * 100.0, 1) if rank else 0.0

    normalized = normalize_weighted_returns(weighted_returns)
    ret_map = detailed_returns.get(ticker, {})
    failed = (failed_by_ticker or {}).get(ticker, [])
    return RelativeStrengthResult(
        ticker=ticker,
        relative_strength_score=normalized.get(ticker, 0.0),
        rank=rank,
        percentile=percentile,
        return_3m_pct=round(ret_map.get("3m"), 2) if ret_map.get("3m") is not None else None,
        return_6m_pct=round(ret_map.get("6m"), 2) if ret_map.get("6m") is not None else None,
        return_12m_pct=round(ret_map.get("12m"), 2) if ret_map.get("12m") is not None else None,
        weighted_return_pct=round(weighted_returns.get(ticker, 0.0), 2),
        failed_conditions=failed,
    )
