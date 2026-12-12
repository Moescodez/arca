import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import List, Dict, Optional
from enum import Enum

"""
Fair Value Gap Multi-Timeframe Analyzer
"""


class FVGType(Enum):
    BULLISH = "bullish"
    BEARISH = "bearish"


@dataclass
class FairValueGap:
    timeframe: str
    fvg_type: FVGType
    top: float
    bottom: float
    mid: float
    created_at: str
    mitigated: bool = False
    mitigation_date: Optional[str] = None
    strength: float = 0.5
    distance_from_price: float = 0.0


class FVGAnalyzer:
    TIMEFRAMES = {
        "1M": {"period": "5y", "interval": "1mo"},
        "1W": {"period": "2y", "interval": "1wk"},
        "1D": {"period": "1y", "interval": "1d"},
        "1H": {"period": "1mo", "interval": "1h"},
        "30M": {"period": "1mo", "interval": "30m"},
        "15M": {"period": "5d", "interval": "15m"},
        "5M": {"period": "5d", "interval": "5m"},
        "1M_tf": {"period": "1d", "interval": "1m"},
    }

    def __init__(self):
        self.min_gap_pct = 0.001

    def detect_fvg(self, df: pd.DataFrame, timeframe: str) -> List[FairValueGap]:
        if len(df) < 3:
            return []

        fvgs = []
        highs = df['High'].values
        lows = df['Low'].values
        opens = df['Open'].values
        closes = df['Close'].values

        for i in range(len(df) - 2):
            c1_high, c1_low = highs[i], lows[i]
            c2_high, c2_low, c2_open, c2_close = highs[i+1], lows[i+1], opens[i+1], closes[i+1]
            c3_high, c3_low = highs[i+2], lows[i+2]

            # Bullish FVG: c1_high < c3_low
            if c1_high < c3_low:
                gap_pct = (c3_low - c1_high) / c1_high
                if gap_pct >= self.min_gap_pct and c2_close > c2_open:
                    strength = min(1.0, abs(c2_close - c2_open) / (c2_high - c2_low + 1e-10) * 1.5)
                    fvgs.append(FairValueGap(
                        timeframe=timeframe,
                        fvg_type=FVGType.BULLISH,
                        top=c3_low,
                        bottom=c1_high,
                        mid=(c3_low + c1_high) / 2,
                        created_at=str(df.index[i]),
                        strength=round(strength, 2)
                    ))

            # Bearish FVG: c1_low > c3_high
            elif c1_low > c3_high:
                gap_pct = (c1_low - c3_high) / c3_high
                if gap_pct >= self.min_gap_pct and c2_close < c2_open:
                    strength = min(1.0, abs(c2_close - c2_open) / (c2_high - c2_low + 1e-10) * 1.5)
                    fvgs.append(FairValueGap(
                        timeframe=timeframe,
                        fvg_type=FVGType.BEARISH,
                        top=c1_low,
                        bottom=c3_high,
                        mid=(c1_low + c3_high) / 2,
                        created_at=str(df.index[i]),
                        strength=round(strength, 2)
                    ))

        return fvgs

    def check_mitigation(self, fvgs: List[FairValueGap], current_price: float, df: pd.DataFrame) -> List[FairValueGap]:
        updated = []
        for fvg in fvgs:
            if fvg.fvg_type == FVGType.BULLISH and fvg.bottom <= current_price <= fvg.top:
                fvg.mitigated = True
                fvg.mitigation_date = str(df.index[-1]) if len(df) > 0 else None
            elif fvg.fvg_type == FVGType.BEARISH and fvg.bottom <= current_price <= fvg.top:
                fvg.mitigated = True
                fvg.mitigation_date = str(df.index[-1]) if len(df) > 0 else None

            if current_price < fvg.bottom:
                fvg.distance_from_price = (fvg.bottom - current_price) / current_price * 100
            elif current_price > fvg.top:
                fvg.distance_from_price = (current_price - fvg.top) / current_price * 100
            else:
                fvg.distance_from_price = 0.0

            updated.append(fvg)
        return updated

    def get_active_fvgs(self, fvgs: List[FairValueGap]) -> List[FairValueGap]:
        return [f for f in fvgs if not f.mitigated]

    def get_nearest_fvgs(self, fvgs: List[FairValueGap], current_price: float, n: int = 3) -> List[FairValueGap]:
        if not fvgs:
            return []
        sorted_fvgs = sorted(fvgs, key=lambda f: abs(f.mid - current_price))
        return sorted_fvgs[:n]

    def generate_fvg_score(self, fvgs_by_tf: Dict[str, List[FairValueGap]], current_price: float) -> Dict:
        all_active = []
        for tf, fvgs in fvgs_by_tf.items():
            active = self.get_active_fvgs(fvgs)
            all_active.extend(active)

        if not all_active:
            return {
                'bullish_bias': 0.0, 'bearish_bias': 0.0,
                'nearest_support': None, 'nearest_resistance': None,
                'confluence_score': 0, 'recommendation': 'NO_FVG_DATA',
                'total_active': 0, 'all_fvgs': []
            }

        bullish = [f for f in all_active if f.fvg_type == FVGType.BULLISH]
        bearish = [f for f in all_active if f.fvg_type == FVGType.BEARISH]

        tf_weights = {"1M": 10, "1W": 8, "1D": 6, "1H": 4, "30M": 3, "15M": 2, "5M": 1.5, "1M_tf": 1}

        b_score = sum(f.strength * tf_weights.get(f.timeframe, 1) for f in bullish)
        be_score = sum(f.strength * tf_weights.get(f.timeframe, 1) for f in bearish)
        total = b_score + be_score

        bullish_bias = b_score / total if total > 0 else 0.0
        bearish_bias = be_score / total if total > 0 else 0.0

        supports = [f for f in bullish if f.mid < current_price]
        resistances = [f for f in bearish if f.mid > current_price]

        nearest_support = min(supports, key=lambda f: current_price - f.mid) if supports else None
        nearest_resistance = min(resistances, key=lambda f: f.mid - current_price) if resistances else None

        confluence = len(set(f.timeframe for f in bullish)) + len(set(f.timeframe for f in bearish))

        if bullish_bias > 0.7 and nearest_support and nearest_support.distance_from_price < 2:
            rec = "STRONG_BUY_ZONE"
        elif bearish_bias > 0.7 and nearest_resistance and nearest_resistance.distance_from_price < 2:
            rec = "STRONG_SELL_ZONE"
        elif nearest_support and nearest_support.distance_from_price < 1:
            rec = "NEAR_SUPPORT"
        elif nearest_resistance and nearest_resistance.distance_from_price < 1:
            rec = "NEAR_RESISTANCE"
        else:
            rec = "NEUTRAL"

        return {
            'bullish_bias': round(bullish_bias, 2),
            'bearish_bias': round(bearish_bias, 2),
            'nearest_support': nearest_support,
            'nearest_resistance': nearest_resistance,
            'confluence_score': confluence,
            'total_active': len(all_active),
            'recommendation': rec,
            'all_fvgs': all_active
        }