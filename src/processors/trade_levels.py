"""
Structure-based invalidation and target selection (Phase 11).

Selects stop and target levels from market structure before ATR fallbacks.
Research / decision-support only — no execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Literal, Optional, Tuple

import numpy as np
import pandas as pd

from configs.settings import MIN_RR
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch
from src.processors.price_sanity import INVALIDATION_RISK_WARN_PCT

InvalidationQuality = Literal["GOOD", "WIDE", "MISSING"]
TargetQuality = Literal["GOOD", "WEAK", "MISSING"]
RRQuality = Literal["GOOD", "WEAK", "BAD"]

SWING_LOOKBACK = 60
SWING_PIVOT = 2
SWING_MIN_DEPTH_PCT = 0.5
ATR_STOP_MULT = 2.0
ATR_TARGET_MULT = 3.0
RR_WEAK_MIN = 1.0


@dataclass
class LevelSelection:
    invalidation_level: Optional[float] = None
    invalidation_source: str = "missing"
    invalidation_quality: InvalidationQuality = "MISSING"
    invalidation_distance_pct: Optional[float] = None
    target_price: Optional[float] = None
    target_source: str = "missing"
    target_quality: TargetQuality = "MISSING"
    max_loss_per_share: Optional[float] = None
    risk_reward_ratio: Optional[float] = None
    rr_quality: RRQuality = "BAD"
    stop_logic: str = ""


def _distance_pct(price: float, level: float) -> float:
    if price <= 0:
        return 0.0
    return round(abs(price - level) / price * 100, 2)


def _recent_swing_low(df: Optional[pd.DataFrame], price: float) -> Optional[float]:
    if df is None or df.empty or "Low" not in df.columns:
        return None
    lows = df["Low"].values
    start = max(SWING_PIVOT, len(lows) - SWING_LOOKBACK)
    for i in range(len(lows) - SWING_PIVOT - 1, start - 1, -1):
        window = lows[i - SWING_PIVOT : i + SWING_PIVOT + 1]
        if len(window) < 2 * SWING_PIVOT + 1:
            continue
        if lows[i] != np.min(window) or lows[i] >= price:
            continue
        left = lows[i - 1]
        right = lows[i + 1]
        depth_pct = min(left - lows[i], right - lows[i]) / price * 100
        if depth_pct >= SWING_MIN_DEPTH_PCT:
            return float(lows[i])
    return None


def _recent_swing_high(df: Optional[pd.DataFrame], price: float) -> Optional[float]:
    if df is None or df.empty or "High" not in df.columns:
        return None
    highs = df["High"].values
    start = max(SWING_PIVOT, len(highs) - SWING_LOOKBACK)
    for i in range(len(highs) - SWING_PIVOT - 1, start - 1, -1):
        window = highs[i - SWING_PIVOT : i + SWING_PIVOT + 1]
        if len(window) < 2 * SWING_PIVOT + 1:
            continue
        if highs[i] != np.max(window) or highs[i] <= price:
            continue
        left = highs[i - 1]
        right = highs[i + 1]
        depth_pct = min(highs[i] - left, highs[i] - right) / price * 100
        if depth_pct >= SWING_MIN_DEPTH_PCT:
            return float(highs[i])
    return None


def _nearest_below(price: float, candidates: List[Tuple[str, float]]) -> Optional[Tuple[str, float]]:
    valid = [(src, lvl) for src, lvl in candidates if lvl > 0 and lvl < price]
    if not valid:
        return None
    return max(valid, key=lambda x: x[1])


def _nearest_above(price: float, candidates: List[Tuple[str, float]]) -> Optional[Tuple[str, float]]:
    valid = [(src, lvl) for src, lvl in candidates if lvl > price]
    if not valid:
        return None
    return min(valid, key=lambda x: x[1])


def _ema_vwap_below(indicators: IndicatorSnapshot, price: float) -> Optional[Tuple[str, float]]:
    levels = []
    if indicators.ema_20 > 0 and indicators.ema_20 < price:
        levels.append(("ema_20", indicators.ema_20))
    if indicators.ema_50 > 0 and indicators.ema_50 < price:
        levels.append(("ema_50", indicators.ema_50))
    if indicators.vwap > 0 and indicators.vwap < price:
        levels.append(("vwap", indicators.vwap))
    if indicators.keltner_lower > 0 and indicators.keltner_lower < price:
        levels.append(("keltner_lower", indicators.keltner_lower))
    return _nearest_below(price, levels)


def _ema_vwap_above(indicators: IndicatorSnapshot, price: float) -> Optional[Tuple[str, float]]:
    levels = []
    if indicators.ema_20 > price:
        levels.append(("ema_20", indicators.ema_20))
    if indicators.ema_50 > price:
        levels.append(("ema_50", indicators.ema_50))
    if indicators.vwap > price:
        levels.append(("vwap", indicators.vwap))
    if indicators.keltner_upper > price:
        levels.append(("keltner_upper", indicators.keltner_upper))
    return _nearest_above(price, levels)


def _resistance_candidates(indicators: IndicatorSnapshot, df: Optional[pd.DataFrame], price: float) -> List[Tuple[str, float]]:
    candidates: List[Tuple[str, float]] = []
    if indicators.resistance > price:
        candidates.append(("resistance", indicators.resistance))
    if indicators.pivot_r1 > price:
        candidates.append(("pivot_r1", indicators.pivot_r1))
    swing_high = _recent_swing_high(df, price)
    if swing_high is not None:
        candidates.append(("swing_high", swing_high))
    return candidates


def _support_candidates(indicators: IndicatorSnapshot, df: Optional[pd.DataFrame], price: float) -> List[Tuple[str, float]]:
    candidates: List[Tuple[str, float]] = []
    if 0 < indicators.support < price:
        candidates.append(("support", indicators.support))
    if 0 < indicators.pivot_s1 < price:
        candidates.append(("pivot_s1", indicators.pivot_s1))
    swing_low = _recent_swing_low(df, price)
    if swing_low is not None:
        candidates.append(("swing_low", swing_low))
    return candidates


def _pattern_measured_move(
    patterns: Optional[List[PatternMatch]],
    bias: str,
    price: float,
) -> Optional[Tuple[str, float]]:
    if not patterns:
        return None
    direction = "bullish" if bias == "long" else "bearish" if bias == "short" else None
    if direction is None:
        return None
    best: Optional[Tuple[str, float, float]] = None
    for p in patterns:
        if p.confidence < 0.5 or p.direction != direction:
            continue
        if bias == "long" and p.target_price > price:
            score = p.confidence
            if best is None or score > best[2]:
                best = (p.pattern, p.target_price, score)
        elif bias == "short" and p.target_price < price:
            score = p.confidence
            if best is None or score > best[2]:
                best = (p.pattern, p.target_price, score)
    if best is None:
        return None
    return best[0], best[1]


def _invalidation_quality(source: str, distance_pct: Optional[float]) -> InvalidationQuality:
    if distance_pct is None:
        return "MISSING"
    if source == "atr_fallback" or distance_pct > INVALIDATION_RISK_WARN_PCT:
        return "WIDE"
    return "GOOD"


def _target_quality(source: str) -> TargetQuality:
    if source in ("missing", ""):
        return "MISSING"
    if source == "atr_fallback":
        return "WEAK"
    return "GOOD"


def _rr_quality(rr: Optional[float]) -> RRQuality:
    if rr is None:
        return "BAD"
    if rr >= MIN_RR:
        return "GOOD"
    if rr >= RR_WEAK_MIN:
        return "WEAK"
    return "BAD"


def select_invalidation(
    indicators: IndicatorSnapshot,
    bias: str,
    df: Optional[pd.DataFrame] = None,
) -> Tuple[Optional[float], str, str]:
    """Return (level, source, stop_logic) for long/short bias."""
    price = indicators.price
    atr = indicators.atr or 0.0
    if price <= 0:
        return None, "missing", ""

    if bias == "long":
        swing = _recent_swing_low(df, price)
        if swing is not None:
            return swing, "swing_low", f"Invalidation below swing low {swing:.2f}"
        if 0 < indicators.support < price:
            return indicators.support, "support", f"Invalidation below support {indicators.support:.2f}"
        struct = _ema_vwap_below(indicators, price)
        if struct:
            src, lvl = struct
            return lvl, src, f"Invalidation below {src.replace('_', ' ')} {lvl:.2f}"
        if atr > 0:
            lvl = price - ATR_STOP_MULT * atr
            return lvl, "atr_fallback", f"Invalidation below ATR buffer {lvl:.2f} ({ATR_STOP_MULT}× ATR)"
        return None, "missing", ""

    if bias == "short":
        swing = _recent_swing_high(df, price)
        if swing is not None:
            return swing, "swing_high", f"Invalidation above swing high {swing:.2f}"
        if indicators.resistance > price:
            return indicators.resistance, "resistance", f"Invalidation above resistance {indicators.resistance:.2f}"
        struct = _ema_vwap_above(indicators, price)
        if struct:
            src, lvl = struct
            return lvl, src, f"Invalidation above {src.replace('_', ' ')} {lvl:.2f}"
        if atr > 0:
            lvl = price + ATR_STOP_MULT * atr
            return lvl, "atr_fallback", f"Invalidation above ATR buffer {lvl:.2f} ({ATR_STOP_MULT}× ATR)"
        return None, "missing", ""

    return None, "missing", ""


def select_target(
    indicators: IndicatorSnapshot,
    bias: str,
    df: Optional[pd.DataFrame] = None,
    patterns: Optional[List[PatternMatch]] = None,
) -> Tuple[Optional[float], str]:
    """Return (target, source) for long/short bias."""
    price = indicators.price
    atr = indicators.atr or 0.0
    if price <= 0:
        return None, "missing"

    if bias == "long":
        resistance_levels = _resistance_candidates(indicators, df, price)
        nearest = _nearest_above(price, resistance_levels)
        if nearest:
            src, lvl = nearest
            return lvl, src
        measured = _pattern_measured_move(patterns, bias, price)
        if measured:
            pattern_name, lvl = measured
            return lvl, f"measured_move:{pattern_name}"
        if atr > 0:
            return price + ATR_TARGET_MULT * atr, "atr_fallback"
        return None, "missing"

    if bias == "short":
        support_levels = _support_candidates(indicators, df, price)
        nearest = _nearest_below(price, support_levels)
        if nearest:
            src, lvl = nearest
            return lvl, src
        measured = _pattern_measured_move(patterns, bias, price)
        if measured:
            pattern_name, lvl = measured
            return lvl, f"measured_move:{pattern_name}"
        if atr > 0:
            return price - ATR_TARGET_MULT * atr, "atr_fallback"
        return None, "missing"

    return None, "missing"


def select_trade_levels(
    indicators: IndicatorSnapshot,
    bias: str,
    df: Optional[pd.DataFrame] = None,
    patterns: Optional[List[PatternMatch]] = None,
) -> LevelSelection:
    """Select invalidation, target, and quality labels from market structure."""
    inv, inv_source, stop_logic = select_invalidation(indicators, bias, df)
    target, target_source = select_target(indicators, bias, df, patterns)

    price = indicators.price if indicators.price > 0 else None
    inv_dist = _distance_pct(price, inv) if price and inv is not None else None
    max_loss = abs(price - inv) if price and inv is not None else None

    rr = None
    if price and max_loss and max_loss > 0 and target is not None:
        rr = round(abs(target - price) / max_loss, 2)

    return LevelSelection(
        invalidation_level=round(inv, 2) if inv is not None else None,
        invalidation_source=inv_source,
        invalidation_quality=_invalidation_quality(inv_source, inv_dist),
        invalidation_distance_pct=inv_dist,
        target_price=round(target, 2) if target is not None else None,
        target_source=target_source,
        target_quality=_target_quality(target_source),
        max_loss_per_share=round(max_loss, 2) if max_loss else None,
        risk_reward_ratio=rr,
        rr_quality=_rr_quality(rr),
        stop_logic=stop_logic,
    )
