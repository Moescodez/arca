import pandas as pd
from typing import Dict, Optional

"""
TradingView Data Fetcher - DISABLED
Yahoo Finance used as primary source
TV integration paused due to MFA/login issues
"""


class TradingViewFetcher:
    """Placeholder - TV data feed disabled. Use YahooFinanceFetcher instead."""
    
    def __init__(self, username: Optional[str] = None, password: Optional[str] = None):
        self.tv = None
        print("ℹ️  TradingView: Disabled (MFA/login issues). Using Yahoo Finance.")
    
    def get_data(self, symbol: str, exchange: str = "NASDAQ", interval: str = "15m",
                 n_bars: int = 500) -> pd.DataFrame:
        return pd.DataFrame()  # Empty - forces Yahoo fallback
    
    def get_multi_timeframe(self, symbol: str, exchange: str = "NASDAQ") -> Dict[str, pd.DataFrame]:
        return {}  # Empty - forces Yahoo fallback
    
    def get_exchange_for_ticker(self, ticker: str) -> str:
        if ticker in ["SOXL", "SOXS", "TQQQ", "SQQQ", "SPXL", "SPXS", "UVXY", "SPY", "QQQ", "IWM", "DIA"]:
            return "AMEX"
        return "NASDAQ"


# Singleton
_tv_fetcher = None

def get_tv_fetcher(username=None, password=None):
    global _tv_fetcher
    if _tv_fetcher is None:
        _tv_fetcher = TradingViewFetcher()
    return _tv_fetcher