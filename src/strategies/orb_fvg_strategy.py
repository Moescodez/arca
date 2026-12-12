import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import Optional, Dict, List
from datetime import datetime, time
from src.processors.fvg_analyzer import FVGAnalyzer, FairValueGap

"""
ORB + FVG Strategy Module
Opening Range Breakout + Fair Value Gap + Order Block Confluence
Designed for 9:45 AM ET entry after first 15M candle closes
"""


@dataclass
class ORBSetup:
    ticker: str
    direction: str  # "long" or "short" or "neutral"
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    or_high: float
    or_low: float
    or_range: float
    close_position_pct: float  # Where did 15M close within range (0-100)
    volume_ratio: float  # vs average
    fvg_present: bool
    fvg_type: Optional[str]
    fvg_distance: float  # % from price to nearest FVG
    htf_bias: str  # daily/weekly bias
    grade: str  # A+/A/B/C/D
    confidence: int  # 0-100
    kill_zone: str  # "ny_open", "london", "asia", "none"
    notes: str
    timestamp: str


class ORBFVGStrategy:
    """
    Opening Range Breakout + Fair Value Gap Strategy
    
    Rules:
    1. Wait for first 15M candle to close (9:45 AM ET)
    2. Mark OR high/low
    3. Determine bias based on close position in range
    4. Check for FVG on 15M, 1H, 1D
    5. Check HTF structure (daily/weekly AOI)
    6. Only enter if 3+ confluence factors align
    7. Enter on 5M pullback to FVG edge or 50% OR
    """
    
    def __init__(self):
        self.fvg_analyzer = FVGAnalyzer()
        self.min_volume_ratio = 1.3  # 30% above average
        self.grade_thresholds = {"A+": 9.0, "A": 8.0, "B": 6.5, "C": 5.0}
    
    def analyze_opening_range(self, df_15m: pd.DataFrame, ticker: str) -> Dict:
        """Analyze the first 15M candle of the session."""
        if len(df_15m) < 1:
            return {'valid': False, 'reason': 'No data'}
        
        # First candle of the day
        first_candle = df_15m.iloc[0]
        or_high = first_candle['High']
        or_low = first_candle['Low']
        or_close = first_candle['Close']
        or_open = first_candle['Open']
        or_range = or_high - or_low
        
        if or_range == 0:
            return {'valid': False, 'reason': 'Zero range'}
        
        # Where did price close within the range? (0 = at low, 100 = at high)
        close_position = (or_close - or_low) / or_range * 100
        
        # Volume check
        avg_volume = df_15m['Volume'].tail(20).mean() if 'Volume' in df_15m.columns else 0
        volume_ratio = first_candle['Volume'] / avg_volume if avg_volume > 0 else 1.0
        
        # Directional bias
        if close_position >= 75 and or_close > or_open:
            bias = "bullish"
        elif close_position <= 25 and or_close < or_open:
            bias = "bearish"
        elif 40 <= close_position <= 60:
            bias = "neutral"  # Chop zone
        else:
            bias = "weak_" + ("bullish" if close_position > 50 else "bearish")
        
        return {
            'valid': True,
            'or_high': or_high,
            'or_low': or_low,
            'or_range': or_range,
            'or_close': or_close,
            'close_position': close_position,
            'volume_ratio': volume_ratio,
            'bias': bias,
            'body_size': abs(or_close - or_open),
            'upper_wick': or_high - max(or_close, or_open),
            'lower_wick': min(or_close, or_open) - or_low
        }
    
    def check_htf_structure(self, df_daily: pd.DataFrame, current_price: float) -> Dict:
        """Check higher timeframe structure for bias."""
        if len(df_daily) < 5:
            return {'bias': 'neutral', 'in_premium_discount': 'unknown'}
        
        # Previous day high/low
        prev_high = df_daily['High'].iloc[-2]
        prev_low = df_daily['Low'].iloc[-2]
        prev_close = df_daily['Close'].iloc[-2]
        
        # Weekly range (approximate from daily)
        week_high = df_daily['High'].tail(5).max()
        week_low = df_daily['Low'].tail(5).min()
        week_mid = (week_high + week_low) / 2
        
        # Premium/Discount
        if current_price > week_mid:
            premium_discount = "premium"
        else:
            premium_discount = "discount"
        
        # Structure
        recent_highs = df_daily['High'].tail(5).values
        recent_lows = df_daily['Low'].tail(5).values
        
        higher_highs = all(recent_highs[i] <= recent_highs[i+1] for i in range(len(recent_highs)-1))
        higher_lows = all(recent_lows[i] <= recent_lows[i+1] for i in range(len(recent_lows)-1))
        lower_highs = all(recent_highs[i] >= recent_highs[i+1] for i in range(len(recent_highs)-1))
        lower_lows = all(recent_lows[i] >= recent_lows[i+1] for i in range(len(recent_lows)-1))
        
        if higher_highs and higher_lows:
            structure = "bullish"
        elif lower_highs and lower_lows:
            structure = "bearish"
        else:
            structure = "chop"
        
        return {
            'bias': structure,
            'premium_discount': premium_discount,
            'prev_day_high': prev_high,
            'prev_day_low': prev_low,
            'week_mid': week_mid,
            'above_prev_high': current_price > prev_high,
            'below_prev_low': current_price < prev_low
        }
    
    def generate_setup(self, ticker: str, df_15m: pd.DataFrame, df_daily: pd.DataFrame,
                      df_1h: Optional[pd.DataFrame] = None) -> ORBSetup:
        """Generate complete ORB+FVG setup for a ticker."""
        
        now = datetime.now()
        timestamp = now.strftime("%Y-%m-%d %H:%M")
        
        # 1. Opening Range Analysis
        or_data = self.analyze_opening_range(df_15m, ticker)
        if not or_data['valid']:
            return ORBSetup(
                ticker=ticker, direction="neutral", entry_price=0, stop_loss=0,
                target_1=0, target_2=0, or_high=0, or_low=0, or_range=0,
                close_position_pct=0, volume_ratio=0, fvg_present=False,
                fvg_type=None, fvg_distance=0, htf_bias="unknown", grade="D",
                confidence=0, kill_zone="none", notes=f"Invalid OR: {or_data['reason']}",
                timestamp=timestamp
            )
        
        current_price = or_data['or_close']
        
        # 2. Higher Timeframe Structure
        htf = self.check_htf_structure(df_daily, current_price)
        
        # 3. FVG Detection on 15M + 1H + 1D
        fvg_15m = self.fvg_analyzer.detect_fvg(df_15m, "15M")
        fvg_1h = self.fvg_analyzer.detect_fvg(df_1h, "1H") if df_1h is not None else []
        
        all_fvgs = fvg_15m + fvg_1h
        active_fvgs = self.fvg_analyzer.get_active_fvgs(all_fvgs)
        nearest_fvgs = self.fvg_analyzer.get_nearest_fvgs(active_fvgs, current_price, 3)
        
        fvg_present = len(nearest_fvgs) > 0
        nearest_fvg = nearest_fvgs[0] if fvg_present else None
        fvg_type = nearest_fvg.fvg_type.value if nearest_fvg else None
        fvg_distance = nearest_fvg.distance_from_price if nearest_fvg else 999
        
        # 4. Kill Zone Check
        et_time = now.time()
        if time(9, 30) <= et_time <= time(11, 0):
            kill_zone = "ny_open"
        elif time(14, 0) <= et_time <= time(16, 0):
            kill_zone = "ny_close"
        else:
            kill_zone = "none"
        
        # 5. Scoring (0-10)
        score = 0.0
        
        # OR Bias (0-2.5)
        if or_data['bias'] == "bullish":
            bias_score = 2.5
        elif or_data['bias'] == "bearish":
            bias_score = 2.5
        elif or_data['bias'] == "neutral":
            bias_score = 0.0
        else:
            bias_score = 1.0
        score += bias_score
        
        # Volume (0-1.5)
        vol_score = 1.5 if or_data['volume_ratio'] >= 1.5 else 1.0 if or_data['volume_ratio'] >= 1.0 else 0.5
        score += vol_score
        
        # HTF Alignment (0-2.0)
        htf_score = 0.0
        if htf['bias'] == or_data['bias'].replace("weak_", ""):
            htf_score = 2.0  # HTF agrees with OR bias
        elif htf['bias'] == "chop":
            htf_score = 0.5
        else:
            htf_score = 0.0  # HTF disagrees
        score += htf_score
        
        # FVG Confluence (0-2.0)
        fvg_score = 0.0
        if fvg_present:
            if nearest_fvg and nearest_fvg.fvg_type.value == or_data['bias']:
                fvg_score = 2.0  # FVG type matches bias direction
            elif fvg_distance < 1.0:
                fvg_score = 1.5  # Very close to FVG
            elif fvg_distance < 3.0:
                fvg_score = 1.0
            else:
                fvg_score = 0.5
        score += fvg_score
        
        # Kill Zone (0-1.0)
        kz_score = 1.0 if kill_zone == "ny_open" else 0.5 if kill_zone == "ny_close" else 0.0
        score += kz_score
        
        # Premium/Discount (0-1.0)
        pd_score = 0.0
        if or_data['bias'] == "bullish" and htf['premium_discount'] == "discount":
            pd_score = 1.0  # Bullish bias + discount = buy low
        elif or_data['bias'] == "bearish" and htf['premium_discount'] == "premium":
            pd_score = 1.0  # Bearish bias + premium = sell high
        score += pd_score
        
        # Grade
        if score >= 9.0:
            grade = "A+"
        elif score >= 8.0:
            grade = "A"
        elif score >= 6.5:
            grade = "B"
        elif score >= 5.0:
            grade = "C"
        else:
            grade = "D"
        
        # Entry/Stop/Target calculation
        if or_data['bias'] == "bullish":
            direction = "long"
            entry = or_data['or_high']  # Break above OR high
            stop = or_data['or_low'] if or_data['or_low'] < entry * 0.99 else entry * 0.98
            target_1 = entry + or_data['or_range'] * 1.5
            target_2 = entry + or_data['or_range'] * 2.5
        elif or_data['bias'] == "bearish":
            direction = "short"
            entry = or_data['or_low']  # Break below OR low
            stop = or_data['or_high'] if or_data['or_high'] > entry * 1.01 else entry * 1.02
            target_1 = entry - or_data['or_range'] * 1.5
            target_2 = entry - or_data['or_range'] * 2.5
        else:
            direction = "neutral"
            entry = current_price
            stop = entry * 0.95
            target_1 = entry * 1.05
            target_2 = entry * 1.10
        
        # Confidence
        confidence = min(95, int(score * 10))
        
        # Notes
        notes_parts = []
        notes_parts.append(f"OR close at {or_data['close_position']:.0f}% of range")
        notes_parts.append(f"Volume {or_data['volume_ratio']:.1f}x avg")
        if fvg_present:
            notes_parts.append(f"FVG {fvg_type} at {fvg_distance:.1f}%")
        notes_parts.append(f"HTF: {htf['bias']} | {htf['premium_discount']}")
        notes_parts.append(f"Kill zone: {kill_zone}")
        
        return ORBSetup(
            ticker=ticker,
            direction=direction,
            entry_price=round(entry, 2),
            stop_loss=round(stop, 2),
            target_1=round(target_1, 2),
            target_2=round(target_2, 2),
            or_high=round(or_data['or_high'], 2),
            or_low=round(or_data['or_low'], 2),
            or_range=round(or_data['or_range'], 2),
            close_position_pct=round(or_data['close_position'], 1),
            volume_ratio=round(or_data['volume_ratio'], 2),
            fvg_present=fvg_present,
            fvg_type=fvg_type,
            fvg_distance=round(fvg_distance, 2),
            htf_bias=htf['bias'],
            grade=grade,
            confidence=confidence,
            kill_zone=kill_zone,
            notes=" | ".join(notes_parts),
            timestamp=timestamp
        )