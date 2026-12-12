"""
Market data collectors (canonical import path).

Legacy implementations remain under ``src.data_fetchers`` for compatibility.
"""

from src.data_fetchers.price_verification import (
    PriceDebugSnapshot,
    format_price_debug,
    normalize_trading_ohlcv,
    resolve_current_price,
)
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.data_fetchers.polygon_fetcher import PolygonDataFetcher
from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher
from src.data_fetchers.news_fetcher import NewsDataFetcher
from src.data_fetchers.tradingview_fetcher import TradingViewFetcher, get_tv_fetcher
from src.data.market_data_service import MarketDataService, MarketDataSnapshot

__all__ = [
    "YahooDataFetcher",
    "PolygonDataFetcher",
    "FinnhubDataFetcher",
    "NewsDataFetcher",
    "TradingViewFetcher",
    "get_tv_fetcher",
    "PriceDebugSnapshot",
    "format_price_debug",
    "normalize_trading_ohlcv",
    "resolve_current_price",
    "MarketDataService",
    "MarketDataSnapshot",
]
