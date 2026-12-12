import numpy as np
from dataclasses import dataclass
from typing import Dict, Optional
import pandas as pd

"""
Options Analysis Engine
IV Rank, expected move, put/call ratio, optimal expiration
"""


@dataclass
class OptionsMetrics:
    ticker: str
    current_price: float
    iv_rank: float           # 0-100, implied volatility percentile
    iv_percentile: float     # 0-100
    expected_move_30d: float  # +/- $ amount for 30 days
    expected_move_pct: float  # +/- % amount
    put_call_ratio: float    # >1 = bearish, <1 = bullish
    optimal_expiration: str  # 30-45 DTE for swings, 0-7 DTE for day trades
    strike_suggestion: float  # Delta 0.30 for direction, 0.70 for ITM
    recommendation: str       # SELL_PREMIUM / BUY_PREMIUM / AVOID
    notes: str


class OptionsAnalyzer:
    """
    Analyzes options metrics using historical volatility data.
    Note: Full options data requires paid API (Polygon, Tradier, etc.)
    This uses approximations from price data.
    """
    
    def __init__(self):
        self.swing_dte = 45      # Days to expiration for swing trades
        self.daytrade_dte = 0    # 0DTE for day trades
        self.leaps_dte = 180     # 6 months for LEAPS
    
    def calculate_iv_rank(self, df: pd.DataFrame, window: int = 252) -> float:
        """Calculate implied volatility rank from historical volatility."""
        if len(df) < window:
            window = len(df)
        
        # Realized volatility (annualized)
        returns = df['Close'].pct_change().dropna()
        if len(returns) < 10:
            return 50.0
        
        # 20-day realized vol
        realized_vol = returns.tail(20).std() * np.sqrt(252) * 100
        
        # Historical range of realized vol
        rolling_vol = returns.rolling(20).std() * np.sqrt(252) * 100
        vol_high = rolling_vol.tail(window).max()
        vol_low = rolling_vol.tail(window).min()
        
        if vol_high == vol_low:
            return 50.0
        
        iv_rank = (realized_vol - vol_low) / (vol_high - vol_low) * 100
        return min(100, max(0, iv_rank))
    
    def expected_move(self, current_price: float, iv_rank: float, days: int = 30) -> Dict:
        """Calculate expected move based on volatility."""
        # Approximate IV from rank (50 = 20% IV, 100 = 40% IV)
        approx_iv = 0.15 + (iv_rank / 100) * 0.25
        
        # Expected move = Price * IV * sqrt(DTE/365)
        move_pct = approx_iv * np.sqrt(days / 365)
        move_dollars = current_price * move_pct
        
        return {
            'move_pct': round(move_pct * 100, 2),
            'move_dollars': round(move_dollars, 2)
        }
    
    def analyze(self, ticker: str, df: pd.DataFrame, trade_type: str = "swing") -> OptionsMetrics:
        """
        trade_type: "daytrade" | "swing" | "leaps"
        """
        current_price = df['Close'].iloc[-1] if not df.empty else 0
        
        iv_rank = self.calculate_iv_rank(df)
        iv_percentile = iv_rank  # Simplified
        
        exp = self.expected_move(current_price, iv_rank, 
                                  1 if trade_type == "daytrade" else 
                                  45 if trade_type == "swing" else 180)
        
        # Put/call ratio approximation from price action
        # Strong uptrend = more calls (low ratio), downtrend = more puts (high ratio)
        returns = df['Close'].pct_change().tail(20)
        bullish_days = sum(1 for r in returns if r > 0)
        bearish_days = len(returns) - bullish_days
        
        if bearish_days > 0:
            pcr = bearish_days / bullish_days if bullish_days > 0 else 2.0
        else:
            pcr = 0.5
        
        # Recommendation
        if iv_rank > 70:
            rec = "SELL_PREMIUM"  # High IV = sell options
        elif iv_rank < 30:
            rec = "BUY_PREMIUM"   # Low IV = buy options
        else:
            rec = "NEUTRAL"
        
        # Optimal expiration
        if trade_type == "daytrade":
            opt_exp = "0DTE / 1DTE"
            strike = current_price * 1.01  # Slightly OTM for direction
        elif trade_type == "swing":
            opt_exp = "30-45 DTE"
            strike = current_price * 0.95  # Slightly ITM for swing
        else:  # leaps
            opt_exp = "6+ months"
            strike = current_price * 0.80  # Deep ITM for LEAPS
        
        notes = f"IV Rank {iv_rank:.0f}% | Expected move: ${exp['move_dollars']} ({exp['move_pct']}%)"
        if trade_type == "swing" and iv_rank > 60:
            notes += " | Consider selling spreads due to high IV"
        
        return OptionsMetrics(
            ticker=ticker,
            current_price=round(current_price, 2),
            iv_rank=round(iv_rank, 1),
            iv_percentile=round(iv_percentile, 1),
            expected_move_30d=exp['move_dollars'],
            expected_move_pct=exp['move_pct'],
            put_call_ratio=round(pcr, 2),
            optimal_expiration=opt_exp,
            strike_suggestion=round(strike, 2),
            recommendation=rec,
            notes=notes
        )