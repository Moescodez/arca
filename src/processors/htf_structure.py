import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import Dict, List, Optional
import time

"""
Higher Timeframe Structure Analyzer
Monthly / Weekly / Daily bias, premium/discount, key levels
"""

@dataclass
class HTFStructure:
    ticker: str
    monthly_bias: str      # bullish / bearish / chop
    weekly_bias: str       # bullish / bearish / chop
    daily_bias: str        # bullish / bearish / chop
    overall_bias: str      # strong_bullish / bullish / neutral / bearish / strong_bearish
    premium_discount: str   # premium / discount / equilibrium
    dealing_range_high: float
    dealing_range_low: float
    dealing_range_mid: float
    current_price: float
    above_monthly_open: bool
    above_weekly_open: bool
    above_daily_open: bool
    nearest_support: float
    nearest_resistance: float
    key_levels: List[float]  # Monthly high/low, weekly high/low, daily high/low
    recommendation: str      # LONG / SHORT / WAIT / AVOID

class HTFStructureAnalyzer:
    """
    Analyzes higher timeframe structure using ICT/SMC concepts:
    - Premium/Discount of dealing range (weekly)
    - Higher highs/lows structure
    - Key levels: previous month/week/day high/low
    - Bias confluence across 3 timeframes
    """
    def analyze(self, ticker: str, df_monthly: pd.DataFrame, df_weekly: pd.DataFrame, 
                df_daily: pd.DataFrame) -> HTFStructure:
        current_price = df_daily['Close'].iloc[-1] if not df_daily.empty else 0

        # Monthly analysis
        monthly_bias = self._get_structure_bias(df_monthly)
        monthly_open = df_monthly['Open'].iloc[-1] if not df_monthly.empty else current_price
        above_monthly_open = current_price > monthly_open

        # Weekly analysis
        weekly_bias = self._get_structure_bias(df_weekly)
        weekly_open = df_weekly['Open'].iloc[-1] if not df_weekly.empty else current_price
        above_weekly_open = current_price > weekly_open

        # Daily analysis
        daily_bias = self._get_structure_bias(df_daily)
        daily_open = df_daily['Open'].iloc[-1] if not df_daily.empty else current_price
        above_daily_open = current_price > daily_open

        # Dealing range (weekly range as reference)
        week_high = df_weekly['High'].tail(4).max() if not df_weekly.empty else current_price * 1.05
        week_low = df_weekly['Low'].tail(4).min() if not df_weekly.empty else current_price * 0.95
        week_mid = (week_high + week_low) / 2

        # Premium/Discount
        if current_price > week_high * 0.95:
            premium_discount = "premium"
        elif current_price < week_low * 1.05:
            premium_discount = "discount"
        else:
            premium_discount = "equilibrium"

        # Overall bias (weighted: monthly 40%, weekly 35%, daily 25%)
        bias_scores = {"bullish": 1, "chop": 0, "bearish": -1}
        overall_score = (bias_scores.get(monthly_bias, 0) * 0.4 + 
                        bias_scores.get(weekly_bias, 0) * 0.35 + 
                        bias_scores.get(daily_bias, 0) * 0.25)

        if overall_score >= 0.7:
            overall_bias = "strong_bullish"
        elif overall_score >= 0.3:
            overall_bias = "bullish"
        elif overall_score <= -0.7:
            overall_bias = "strong_bearish"
        elif overall_score <= -0.3:
            overall_bias = "bearish"
        else:
            overall_bias = "neutral"

        # Key levels
        key_levels = []
        if not df_monthly.empty and len(df_monthly) >= 2:
            key_levels.extend([df_monthly['High'].iloc[-2], df_monthly['Low'].iloc[-2]])
        if not df_weekly.empty and len(df_weekly) >= 2:
            key_levels.extend([df_weekly['High'].iloc[-2], df_weekly['Low'].iloc[-2]])
        if not df_daily.empty and len(df_daily) >= 2:
            key_levels.extend([df_daily['High'].iloc[-2], df_daily['Low'].iloc[-2]])

        key_levels = sorted(list(set([round(x, 2) for x in key_levels if x > 0])))

        # Nearest support/resistance
        supports = [l for l in key_levels if l < current_price]
        resistances = [l for l in key_levels if l > current_price]
        nearest_support = max(supports) if supports else current_price * 0.95
        nearest_resistance = min(resistances) if resistances else current_price * 1.05

        # Recommendation
        if overall_bias in ["strong_bullish", "bullish"] and premium_discount in ["discount", "equilibrium"]:
            rec = "LONG"
        elif overall_bias in ["strong_bearish", "bearish"] and premium_discount in ["premium", "equilibrium"]:
            rec = "SHORT"
        elif overall_bias == "neutral" and premium_discount == "equilibrium":
            rec = "WAIT"
        else:
            rec = "AVOID"  # Bias and premium/discount conflict

        return HTFStructure(
            ticker=ticker,
            monthly_bias=monthly_bias,
            weekly_bias=weekly_bias,
            daily_bias=daily_bias,
            overall_bias=overall_bias,
            premium_discount=premium_discount,
            dealing_range_high=round(week_high, 2),
            dealing_range_low=round(week_low, 2),
            dealing_range_mid=round(week_mid, 2),
            current_price=round(current_price, 2),
            above_monthly_open=above_monthly_open,
            above_weekly_open=above_weekly_open,
            above_daily_open=above_daily_open,
            nearest_support=round(nearest_support, 2),
            nearest_resistance=round(nearest_resistance, 2),
            key_levels=key_levels,
            recommendation=rec
        )

    def _get_structure_bias(self, df: pd.DataFrame) -> str:
        """Determine if market is making higher highs/lows (bullish), lower highs/lows (bearish), or chop."""
        if len(df) < 5:
            return "chop"

        highs = df['High'].tail(5).values
        lows = df['Low'].tail(5).values

        # Check for higher highs and higher lows
        hh = all(highs[i] <= highs[i+1] for i in range(len(highs)-1))
        hl = all(lows[i] <= lows[i+1] for i in range(len(lows)-1))

        # Check for lower highs and lower lows
        lh = all(highs[i] >= highs[i+1] for i in range(len(highs)-1))
        ll = all(lows[i] >= lows[i+1] for i in range(len(lows)-1))

        if hh and hl:
            return "bullish"
        elif lh and ll:
            return "bearish"
        else:
            return "chop"

    def batch_analyze(self, tickers: List[str], fetcher) -> Dict[str, HTFStructure]:
        """Analyze HTF structure for multiple tickers."""
        results = {}
        for ticker in tickers:
            print(f"📊 HTF Structure: {ticker}...")
            try:
                df_m = fetcher.get_data(ticker, "5y", "1mo")
                df_w = fetcher.get_data(ticker, "2y", "1wk")
                df_d = fetcher.get_data(ticker, "1y", "1d")

                if df_d.empty:
                    continue

                results[ticker] = self.analyze(ticker, df_m, df_w, df_d)
                time.sleep(1)
            except Exception as e:
                print(f"   ⚠️  Error: {e}")
        return results