import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import List
from scipy.signal import find_peaks

"""
Pattern Recognition Engine
Detects chart patterns in price data
"""


@dataclass
class PatternMatch:
    pattern: str
    direction: str  # "bullish", "bearish", "neutral"
    confidence: float  # 0-1
    risk_reward: float
    entry_price: float
    stop_loss: float
    target_price: float
    description: str


class PatternEngine:
    def detect(self, df: pd.DataFrame, ticker: str, tf: str = "1D") -> List[PatternMatch]:
        if df.empty or len(df) < 30:
            return []

        patterns = []
        high = df["High"].values
        low = df["Low"].values
        close = df["Close"].values

        # Check each pattern type
        p = self._check_head_shoulders(high, low, close)
        if p: patterns.append(p)

        p = self._check_double_top_bottom(high, low, close)
        if p: patterns.append(p)

        p = self._check_flags(high, low, close)
        if p: patterns.append(p)

        p = self._check_wedges(high, low, close)
        if p: patterns.append(p)

        p = self._check_triangles(high, low, close)
        if p: patterns.append(p)

        p = self._check_cup_handle(high, low, close)
        if p: patterns.append(p)

        p = self._check_breakouts(high, low, close)
        if p: patterns.append(p)

        # Add ticker info to each pattern
        for p in patterns:
            p.description = f"{ticker} {tf}: {p.pattern} - {p.description}"

        return patterns

    def _check_head_shoulders(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 30:
            return None
        # Simplified: Look for 3 peaks with middle highest
        recent_highs = high[-20:]
        if len(recent_highs) < 5:
            return None

        # Find local maxima
        peaks, _ = find_peaks(recent_highs, distance=3, prominence=np.std(recent_highs)*0.5)
        if len(peaks) < 3:
            return None

        # Check if middle peak is highest
        peak_vals = recent_highs[peaks]
        if np.argmax(peak_vals) == 1 and len(peak_vals) >= 3:
            # Head and shoulders detected
            neckline = np.min(recent_highs[peaks[0]:peaks[2]])
            current = close[-1]
            if current < neckline:
                target = neckline - (peak_vals[1] - neckline)
                return PatternMatch(
                    pattern="Head & Shoulders",
                    direction="bearish",
                    confidence=0.65,
                    risk_reward=abs(target - current) / (peak_vals[1] - current),
                    entry_price=round(current, 2),
                    stop_loss=round(peak_vals[1] + 0.5, 2),
                    target_price=round(target, 2),
                    description="Classic H&S breakdown, target measured move"
                )
        return None

    def _check_double_top_bottom(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 25:
            return None
        recent = close[-20:]
        peaks, _ = find_peaks(recent, distance=5, prominence=np.std(recent)*0.3)
        troughs, _ = find_peaks(-recent, distance=5, prominence=np.std(recent)*0.3)

        if len(peaks) >= 2:
            # Double top
            if abs(recent[peaks[-1]] - recent[peaks[-2]]) < np.std(recent) * 0.3:
                neckline = np.min(recent[peaks[-2]:peaks[-1]])
                if close[-1] < neckline:
                    target = neckline - (recent[peaks[-2]] - neckline)
                    return PatternMatch(
                        pattern="Double Top",
                        direction="bearish",
                        confidence=0.6,
                        risk_reward=abs(target - close[-1]) / (recent[peaks[-2]] - close[-1]),
                        entry_price=round(close[-1], 2),
                        stop_loss=round(recent[peaks[-2]] + 0.5, 2),
                        target_price=round(target, 2),
                        description="Double top confirmed with neckline break"
                    )

        if len(troughs) >= 2:
            # Double bottom
            if abs(recent[troughs[-1]] - recent[troughs[-2]]) < np.std(recent) * 0.3:
                neckline = np.max(recent[troughs[-2]:troughs[-1]])
                if close[-1] > neckline:
                    target = neckline + (neckline - recent[troughs[-2]])
                    return PatternMatch(
                        pattern="Double Bottom",
                        direction="bullish",
                        confidence=0.6,
                        risk_reward=abs(target - close[-1]) / (close[-1] - recent[troughs[-2]]),
                        entry_price=round(close[-1], 2),
                        stop_loss=round(recent[troughs[-2]] - 0.5, 2),
                        target_price=round(target, 2),
                        description="Double bottom confirmed with neckline break"
                    )
        return None

    def _check_flags(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 15:
            return None
        # Flag: tight consolidation after strong move
        recent = close[-15:]
        if np.std(recent) / np.mean(recent) < 0.02:
            # Check prior trend
            prior = close[-30:-15]
            if len(prior) > 0:
                prior_change = (recent[0] - prior[0]) / prior[0]
                if prior_change > 0.05:
                    return PatternMatch(
                        pattern="Bull Flag",
                        direction="bullish",
                        confidence=0.55,
                        risk_reward=2.0,
                        entry_price=round(close[-1], 2),
                        stop_loss=round(np.min(recent), 2),
                        target_price=round(close[-1] * 1.05, 2),
                        description="Bull flag after strong uptrend"
                    )
                elif prior_change < -0.05:
                    return PatternMatch(
                        pattern="Bear Flag",
                        direction="bearish",
                        confidence=0.55,
                        risk_reward=2.0,
                        entry_price=round(close[-1], 2),
                        stop_loss=round(np.max(recent), 2),
                        target_price=round(close[-1] * 0.95, 2),
                        description="Bear flag after strong downtrend"
                    )
        return None

    def _check_wedges(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 20:
            return None
        # Rising wedge: higher highs, higher lows but converging
        recent_h = high[-20:]
        recent_l = low[-20:]

        h_slope = np.polyfit(range(len(recent_h)), recent_h, 1)[0]
        l_slope = np.polyfit(range(len(recent_l)), recent_l, 1)[0]

        if h_slope > 0 and l_slope > 0 and h_slope < l_slope:
            return PatternMatch(
                pattern="Rising Wedge",
                direction="bearish",
                confidence=0.6,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(np.max(recent_h), 2),
                target_price=round(close[-1] - (np.max(recent_h) - np.min(recent_l)), 2),
                description="Rising wedge - bearish reversal expected"
            )

        if h_slope < 0 and l_slope < 0 and h_slope > l_slope:
            return PatternMatch(
                pattern="Falling Wedge",
                direction="bullish",
                confidence=0.6,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(np.min(recent_l), 2),
                target_price=round(close[-1] + (np.max(recent_h) - np.min(recent_l)), 2),
                description="Falling wedge - bullish reversal expected"
            )
        return None

    def _check_triangles(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 20:
            return None
        recent_h = high[-20:]
        recent_l = low[-20:]

        h_slope = np.polyfit(range(len(recent_h)), recent_h, 1)[0]
        l_slope = np.polyfit(range(len(recent_l)), recent_l, 1)[0]

        if abs(h_slope) < 0.01 and l_slope > 0.01:
            return PatternMatch(
                pattern="Ascending Triangle",
                direction="bullish",
                confidence=0.55,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(np.min(recent_l), 2),
                target_price=round(np.max(recent_h) + (np.max(recent_h) - np.min(recent_l)), 2),
                description="Ascending triangle - bullish breakout expected"
            )

        if h_slope < -0.01 and abs(l_slope) < 0.01:
            return PatternMatch(
                pattern="Descending Triangle",
                direction="bearish",
                confidence=0.55,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(np.max(recent_h), 2),
                target_price=round(np.min(recent_l) - (np.max(recent_h) - np.min(recent_l)), 2),
                description="Descending triangle - bearish breakdown expected"
            )
        return None

    def _check_cup_handle(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 40:
            return None
        # Look for U-shape in last 30 candles
        recent = close[-30:]
        mid = len(recent) // 2
        left = recent[:mid]
        right = recent[mid:]
        if np.min(left) > recent[0] * 0.95 and np.min(right) > recent[-1] * 0.95 and np.min(recent) < recent[0] * 0.9:
            # Cup shape detected
            handle = close[-10:]
            if np.max(handle) < recent[-1] * 1.02:
                return PatternMatch(
                    pattern="Cup & Handle",
                    direction="bullish",
                    confidence=0.5,
                    risk_reward=3.0,
                    entry_price=round(close[-1], 2),
                    stop_loss=round(np.min(handle), 2),
                    target_price=round(recent[0] + (recent[0] - np.min(recent)), 2),
                    description="Cup and handle formation - classic bullish continuation"
                )
        return None

    def _check_breakouts(self, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PatternMatch:
        if len(close) < 20:
            return None
        # Check for break above 20-day high or below 20-day low
        high_20 = np.max(high[-20:-1])
        low_20 = np.min(low[-20:-1])

        if close[-1] > high_20 * 1.01:
            return PatternMatch(
                pattern="Breakout",
                direction="bullish",
                confidence=0.7,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(low_20, 2),
                target_price=round(close[-1] + (close[-1] - low_20), 2),
                description=f"Breakout above 20-day high ({high_20:.2f})"
            )

        if close[-1] < low_20 * 0.99:
            return PatternMatch(
                pattern="Breakdown",
                direction="bearish",
                confidence=0.7,
                risk_reward=2.0,
                entry_price=round(close[-1], 2),
                stop_loss=round(high_20, 2),
                target_price=round(close[-1] - (high_20 - close[-1]), 2),
                description=f"Breakdown below 20-day low ({low_20:.2f})"
            )
        return None