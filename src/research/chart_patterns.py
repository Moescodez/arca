"""CHART-WATCHER1 — local pattern detection (candidates only, not confirmation)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from scipy.signal import find_peaks


def detect_chart_patterns(
    df: pd.DataFrame,
    ticker: str,
    timeframe: str,
    indicators: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return pattern candidates with key levels — research-only."""
    if df.empty or len(df) < 30:
        return []

    sym = ticker.upper().strip()
    tf = timeframe.strip()
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    close = df["Close"].values.astype(float)
    patterns: List[Dict[str, Any]] = []

    for fn in (
        _falling_wedge,
        _rising_wedge,
        _bull_flag,
        _bear_flag,
        _double_top_bottom,
        _rsi_divergence,
    ):
        p = fn(high, low, close, sym, tf, indicators)
        if p:
            patterns.extend(p if isinstance(p, list) else [p])

    return patterns


def _base_pattern(
    *,
    pattern_name: str,
    direction: str,
    timeframe: str,
    ticker: str,
    confidence: float,
    key_levels: Dict[str, Any],
    target_candidate: Optional[float],
    invalidation_candidate: Optional[float],
    evidence: str,
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "pattern_name": pattern_name,
        "direction": direction,
        "timeframe": timeframe,
        "ticker": ticker.upper(),
        "confidence": round(confidence, 2),
        "detected_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "key_levels": key_levels,
        "target_candidate": target_candidate,
        "invalidation_candidate": invalidation_candidate,
        "evidence": evidence,
        "warnings": warnings or ["Pattern candidate — not confirmation"],
        "backtest_status": "candidate_unvalidated",
        "usable_for_risk_plan": confidence >= 0.55,
        "research_only": True,
        "manual_review_required": True,
    }


def _falling_wedge(high, low, close, ticker, tf, _ind) -> Optional[Dict[str, Any]]:
    window = 40
    if len(close) < window:
        return None
    h = high[-window:]
    l = low[-window:]
    x = np.arange(len(h))
    hs = np.polyfit(x, h, 1)[0]
    ls = np.polyfit(x, l, 1)[0]
    if hs >= 0 or ls >= 0 or abs(hs) <= abs(ls):
        return None
    width_start = h[0] - l[0]
    width_end = h[-1] - l[-1]
    if width_end >= width_start * 0.85:
        return None
    breakout = float(h[-1])
    invalidation = float(l[-1])
    return _base_pattern(
        pattern_name="falling_wedge_candidate",
        direction="bullish",
        timeframe=tf,
        ticker=ticker,
        confidence=0.58,
        key_levels={"breakout_watch": breakout, "invalidation": invalidation},
        target_candidate=round(breakout + (breakout - invalidation), 2),
        invalidation_candidate=invalidation,
        evidence="Lower highs + lower lows with contracting range and downward slopes",
    )


def _rising_wedge(high, low, close, ticker, tf, _ind) -> Optional[Dict[str, Any]]:
    window = 40
    if len(close) < window:
        return None
    h = high[-window:]
    l = low[-window:]
    x = np.arange(len(h))
    hs = np.polyfit(x, h, 1)[0]
    ls = np.polyfit(x, l, 1)[0]
    if hs <= 0 or ls <= 0 or hs <= ls:
        return None
    width_start = h[0] - l[0]
    width_end = h[-1] - l[-1]
    if width_end >= width_start * 0.85:
        return None
    breakdown = float(l[-1])
    invalidation = float(h[-1])
    return _base_pattern(
        pattern_name="rising_wedge_candidate",
        direction="bearish",
        timeframe=tf,
        ticker=ticker,
        confidence=0.56,
        key_levels={"breakdown_watch": breakdown, "invalidation": invalidation},
        target_candidate=round(breakdown - (invalidation - breakdown), 2),
        invalidation_candidate=invalidation,
        evidence="Higher highs + higher lows with contracting range and upward slopes",
    )


def _bull_flag(high, low, close, ticker, tf, _ind) -> Optional[Dict[str, Any]]:
    if len(close) < 25:
        return None
    impulse = close[-20:-8]
    flag = close[-8:]
    if impulse[-1] <= impulse[0] * 1.03:
        return None
    if flag.max() - flag.min() > impulse[-1] * 0.06:
        return None
    breakout = float(high[-8:].max())
    return _base_pattern(
        pattern_name="bull_flag_candidate",
        direction="bullish",
        timeframe=tf,
        ticker=ticker,
        confidence=0.52,
        key_levels={"breakout_level": breakout, "flag_low": float(low[-8:].min())},
        target_candidate=round(breakout + (impulse[-1] - impulse[0]), 2),
        invalidation_candidate=float(low[-8:].min()),
        evidence="Impulse up followed by tight consolidation",
        warnings=["Low-confidence pattern candidate — watchlist only"],
    )


def _bear_flag(high, low, close, ticker, tf, _ind) -> Optional[Dict[str, Any]]:
    if len(close) < 25:
        return None
    impulse = close[-20:-8]
    flag = close[-8:]
    if impulse[-1] >= impulse[0] * 0.97:
        return None
    if flag.max() - flag.min() > abs(impulse[-1]) * 0.06:
        return None
    breakdown = float(low[-8:].min())
    return _base_pattern(
        pattern_name="bear_flag_candidate",
        direction="bearish",
        timeframe=tf,
        ticker=ticker,
        confidence=0.52,
        key_levels={"breakdown_level": breakdown, "flag_high": float(high[-8:].max())},
        target_candidate=round(breakdown - (impulse[0] - impulse[-1]), 2),
        invalidation_candidate=float(high[-8:].max()),
        evidence="Impulse down followed by tight consolidation",
        warnings=["Low-confidence pattern candidate — watchlist only"],
    )


def _double_top_bottom(high, low, close, ticker, tf, _ind) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if len(close) < 30:
        return out
    peaks, _ = find_peaks(high[-30:], distance=4, prominence=np.std(high[-30:]) * 0.4)
    troughs, _ = find_peaks(-low[-30:], distance=4, prominence=np.std(low[-30:]) * 0.4)
    if len(peaks) >= 2:
        p1, p2 = high[-30:][peaks[-2]], high[-30:][peaks[-1]]
        if abs(p1 - p2) / p1 < 0.02:
            out.append(
                _base_pattern(
                    pattern_name="double_top_candidate",
                    direction="bearish",
                    timeframe=tf,
                    ticker=ticker,
                    confidence=0.54,
                    key_levels={"neckline": float(np.min(low[-30:][peaks[-2] : peaks[-1] + 1]))},
                    target_candidate=round(float(np.min(low[-30:][peaks[-2] : peaks[-1] + 1])), 2),
                    invalidation_candidate=round(float(max(p1, p2) * 1.01), 2),
                    evidence="Two similar swing highs within 2%",
                )
            )
    if len(troughs) >= 2:
        t1, t2 = low[-30:][troughs[-2]], low[-30:][troughs[-1]]
        if abs(t1 - t2) / t1 < 0.02:
            out.append(
                _base_pattern(
                    pattern_name="double_bottom_candidate",
                    direction="bullish",
                    timeframe=tf,
                    ticker=ticker,
                    confidence=0.54,
                    key_levels={"neckline": float(np.max(high[-30:][troughs[-2] : troughs[-1] + 1]))},
                    target_candidate=round(float(np.max(high[-30:][troughs[-2] : troughs[-1] + 1])), 2),
                    invalidation_candidate=round(float(min(t1, t2) * 0.99), 2),
                    evidence="Two similar swing lows within 2%",
                )
            )
    return out


def _rsi_divergence(high, low, close, ticker, tf, indicators) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if len(close) < 30:
        return out
    from src.research.chart_indicators import _rsi

    rsi = _rsi(close, 14)
    price_window = close[-20:]
    rsi_window = rsi[-20:]
    if len(price_window) < 10:
        return out
    p_min_i = int(np.argmin(price_window))
    p_max_i = int(np.argmax(price_window))
    if p_min_i > 5 and price_window[-1] <= price_window[p_min_i] and rsi_window[-1] > rsi_window[p_min_i]:
        out.append(
            _base_pattern(
                pattern_name="bullish_rsi_divergence_candidate",
                direction="bullish",
                timeframe=tf,
                ticker=ticker,
                confidence=0.5,
                key_levels={"price_low": float(price_window[p_min_i]), "rsi_low_bar": p_min_i},
                target_candidate=None,
                invalidation_candidate=float(price_window[p_min_i] * 0.98),
                evidence="Price lower low vs RSI higher low (candidate)",
                warnings=["Divergence candidate requires manual confirmation"],
            )
        )
    if p_max_i > 5 and price_window[-1] >= price_window[p_max_i] and rsi_window[-1] < rsi_window[p_max_i]:
        out.append(
            _base_pattern(
                pattern_name="bearish_rsi_divergence_candidate",
                direction="bearish",
                timeframe=tf,
                ticker=ticker,
                confidence=0.5,
                key_levels={"price_high": float(price_window[p_max_i]), "rsi_high_bar": p_max_i},
                target_candidate=None,
                invalidation_candidate=float(price_window[p_max_i] * 1.02),
                evidence="Price higher high vs RSI lower high (candidate)",
                warnings=["Divergence candidate requires manual confirmation"],
            )
        )
    return out
