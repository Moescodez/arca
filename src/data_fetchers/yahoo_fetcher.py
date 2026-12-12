import yfinance as yf
import pandas as pd
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
import time
import logging

from src.utils.log_sanitize import safe_log_message
from src.data_fetchers.price_verification import (
    PRICE_SOURCE_ADJUSTED_CLOSE,
    PriceDebugSnapshot,
    detect_mixed_adjustment,
    flatten_yahoo_columns,
    format_price_debug,
    latest_bar_fields,
    normalize_raw_ohlcv,
    normalize_trading_ohlcv,
    resolve_current_price,
)

"""
Yahoo Finance Data Fetcher
Optimized for macOS M2 - minimal memory footprint
Handles unstable networks with retries
"""

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger("yfinance").setLevel(logging.WARNING)

OHLCV_PERIOD_FALLBACKS = ("6mo", "1y", "2y")


@dataclass
class OhlcvFetchMeta:
    """Result metadata for one OHLCV fetch (no fake bars)."""

    ticker: str
    period: str
    interval: str
    source: str = "empty"
    dataframe: pd.DataFrame = field(default_factory=pd.DataFrame)
    attempts: List[str] = field(default_factory=list)
    reason: Optional[str] = None
    fallback_used: Optional[str] = None

    def failure_message(self, ticker: Optional[str] = None) -> str:
        sym = ticker or self.ticker
        attempts_txt = " → ".join(self.attempts) if self.attempts else self.source
        base = (
            f"{sym}: OHLCV missing | attempted={attempts_txt} | "
            f"period={self.period} | interval={self.interval}"
        )
        if self.reason:
            base += f" | reason={self.reason}"
        if self.fallback_used:
            base += f" | fallback={self.fallback_used}"
        return base


class YahooDataFetcher:
    """
    Fetches OHLCV and info data from Yahoo Finance with caching and retry logic.

    Phase 12.5 policy: ``auto_adjust=True`` for all trading OHLCV so Close/High/Low/Open
    share one split-adjusted basis. ``current_price`` = latest adjusted Close.
    """

    def __init__(self, cache_ttl: int = 300):
        self._cache: Dict[str, pd.DataFrame] = {}
        self._cache_time: Dict[str, float] = {}
        self.cache_ttl = cache_ttl  # seconds
        self._last_meta: Dict[str, OhlcvFetchMeta] = {}

    def _yf_symbol(self, ticker: str) -> str:
        sym = str(ticker or "").strip().upper()
        if sym.startswith("$"):
            sym = sym[1:]
        if sym == "VIX":
            return "^VIX"
        if sym == "DX-Y.NYB":
            return "DX-Y.NYB"
        return sym

    def _download_yfinance(
        self,
        ticker: str,
        period: str,
        interval: str,
        *,
        auto_adjust: bool,
    ) -> tuple[pd.DataFrame, Optional[str]]:
        yf_ticker = self._yf_symbol(ticker)
        last_err: Optional[str] = None
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(2)
                data = yf.download(
                    yf_ticker,
                    period=period,
                    interval=interval,
                    progress=False,
                    timeout=30,
                    auto_adjust=auto_adjust,
                )
                if not data.empty:
                    normalized = (
                        normalize_trading_ohlcv(data, auto_adjust=True)
                        if auto_adjust
                        else normalize_raw_ohlcv(data)
                    )
                    return normalized, None
                last_err = "yfinance download returned empty"
                break
            except Exception as e:
                last_err = safe_log_message(str(e)[:160])
                if attempt < 2:
                    time.sleep(2)
        return pd.DataFrame(), last_err

    def _download_history(
        self,
        ticker: str,
        period: str,
        interval: str,
        *,
        auto_adjust: bool,
    ) -> tuple[pd.DataFrame, Optional[str]]:
        """Ticker.history fallback when bulk download is empty."""
        try:
            hist = yf.Ticker(self._yf_symbol(ticker)).history(
                period=period,
                interval=interval,
                auto_adjust=auto_adjust,
            )
            if hist is None or hist.empty:
                return pd.DataFrame(), "Ticker.history returned empty"
            if auto_adjust:
                return normalize_trading_ohlcv(hist, auto_adjust=True), None
            return normalize_raw_ohlcv(hist), None
        except Exception as e:
            return pd.DataFrame(), safe_log_message(str(e)[:160])

    def get_data_with_meta(
        self,
        ticker: str,
        period: str = "3mo",
        interval: str = "1d",
    ) -> OhlcvFetchMeta:
        """Fetch OHLCV with full attempt trail (no fabricated bars)."""
        symbol = self._yf_symbol(ticker)
        meta = OhlcvFetchMeta(ticker=symbol, period=period, interval=interval)
        cache_key = f"{symbol}_{period}_{interval}_adj"
        now = time.time()

        if cache_key in self._cache and (now - self._cache_time.get(cache_key, 0)) < self.cache_ttl:
            cached = self._cache[cache_key].copy()
            meta.dataframe = cached
            meta.source = "yahoo_cache"
            meta.attempts.append("yahoo_cache")
            self._last_meta[symbol] = meta
            return meta

        periods_to_try = [period]
        for fb in OHLCV_PERIOD_FALLBACKS:
            if fb not in periods_to_try:
                periods_to_try.append(fb)

        last_reason: Optional[str] = None
        for try_period in periods_to_try:
            meta.attempts.append(f"yahoo_download:{try_period}")
            df, err = self._download_yfinance(symbol, try_period, interval, auto_adjust=True)
            if not df.empty:
                meta.dataframe = df
                meta.source = "yahoo_download"
                meta.period = try_period
                meta.fallback_used = try_period if try_period != period else None
                self._cache[cache_key] = df.copy()
                self._cache_time[cache_key] = now
                self._last_meta[symbol] = meta
                return meta
            last_reason = err or "download empty"

            meta.attempts.append(f"yahoo_history:{try_period}")
            df, err = self._download_history(symbol, try_period, interval, auto_adjust=True)
            if not df.empty:
                meta.dataframe = df
                meta.source = "yahoo_history"
                meta.period = try_period
                meta.fallback_used = f"history:{try_period}"
                self._cache[cache_key] = df.copy()
                self._cache_time[cache_key] = now
                self._last_meta[symbol] = meta
                return meta
            last_reason = err or last_reason

        meta.reason = last_reason or "all Yahoo OHLCV attempts empty"
        meta.source = "empty"
        self._last_meta[symbol] = meta
        logger.debug(meta.failure_message())
        return meta

    def get_data(self, ticker: str, period: str = "3mo", interval: str = "1d") -> pd.DataFrame:
        """Fetch split-adjusted OHLCV (auto_adjust=True) with caching."""
        return self.get_data_with_meta(ticker, period, interval).dataframe

    def get_data_raw(self, ticker: str, period: str = "5d", interval: str = "1d") -> pd.DataFrame:
        """Fetch unadjusted OHLCV for debug comparison only (not used for grading)."""
        df, _ = self._download_yfinance(ticker, period, interval, auto_adjust=False)
        if not df.empty:
            return df
        df, _ = self._download_history(ticker, period, interval, auto_adjust=False)
        return df

    def get_live_quote(self, ticker: str) -> Dict[str, Optional[Any]]:
        """Best-effort live quote from yfinance fast_info / history fallback."""
        result: Dict[str, Optional[Any]] = {
            "price": None,
            "source": None,
            "fast_info_last_price": None,
            "regular_market_price": None,
        }
        symbol = self._yf_symbol(ticker)
        try:
            stock = yf.Ticker(symbol)
            try:
                fast_info = getattr(stock, "fast_info", None)
                if fast_info is not None:
                    last_price = getattr(fast_info, "last_price", None)
                    if last_price is None and hasattr(fast_info, "get"):
                        last_price = fast_info.get("lastPrice") or fast_info.get("last_price")
                    if last_price is not None:
                        result["fast_info_last_price"] = float(last_price)
                        result["price"] = float(last_price)
                        result["source"] = "yahoo_fast_info_last_price"
                        result["regular_market_price"] = float(last_price)
            except Exception:
                pass

            if result["price"] is None:
                hist = stock.history(period="5d", auto_adjust=True)
                if not hist.empty:
                    last = float(hist["Close"].iloc[-1])
                    result["price"] = last
                    result["regular_market_price"] = last
                    result["source"] = "yahoo_history_5d_adj_close"
        except Exception as e:
            logger.warning(
                "Live quote fetch failed for %s: %s",
                ticker,
                safe_log_message(str(e)[:120]),
            )
        return result

    def get_price_debug(self, ticker: str, period: str = "3mo", interval: str = "1d") -> PriceDebugSnapshot:
        """Build a full price-source debug snapshot for one ticker."""
        trading_df = self.get_data(ticker, period, interval)
        raw_df = self.get_data_raw(ticker, period="5d", interval=interval)
        quote = self.get_live_quote(ticker)

        snap = PriceDebugSnapshot(ticker=ticker.upper())
        if not trading_df.empty:
            bar = latest_bar_fields(trading_df)
            snap.latest_open = bar.get("Open")
            snap.latest_high = bar.get("High")
            snap.latest_low = bar.get("Low")
            snap.latest_close = bar.get("Close")
            snap.latest_volume = bar.get("Volume")
            snap.last_candle_date = bar.get("date")
            chosen, source = resolve_current_price(trading_df)
            snap.chosen_current_price = chosen
            snap.price_source = source
            snap.ohlcv_adjustment_policy = str(
                trading_df.attrs.get("ohlcv_adjustment", "yfinance_auto_adjust_true")
            )

        if not raw_df.empty:
            raw_bar = latest_bar_fields(flatten_yahoo_columns(raw_df))
            snap.raw_close = raw_bar.get("Close")
            snap.latest_adj_close = raw_bar.get("Adj Close") or raw_bar.get("Close")
            snap.close_vs_adj_close_pct = detect_mixed_adjustment(
                snap.raw_close,
                raw_bar.get("Adj Close"),
            )
            if snap.close_vs_adj_close_pct and snap.close_vs_adj_close_pct > 0.5:
                snap.notes.append(
                    f"Raw Close vs Adj Close differ by {snap.close_vs_adj_close_pct}% "
                    "(expected on split-adjusted names; trading uses adjusted Close)"
                )

        snap.fast_info_last_price = quote.get("fast_info_last_price")
        snap.regular_market_price = quote.get("regular_market_price") or quote.get("price")
        snap.quote_source = quote.get("source")

        if snap.chosen_current_price and quote.get("price"):
            delta = abs(float(quote["price"]) - snap.chosen_current_price) / snap.chosen_current_price * 100
            if delta > 5.0:
                snap.notes.append(
                    f"Live quote ${quote['price']:.2f} differs from latest close "
                    f"${snap.chosen_current_price:.2f} by {delta:.1f}%"
                )

        if trading_df.empty:
            snap.notes.append("No trading OHLCV returned from Yahoo")
            snap.price_source = "missing"
        else:
            from src.processors.indicators import IndicatorEngine

            indicators = IndicatorEngine().calculate(trading_df, ticker.upper(), "1D")
            snap.indicator_price = indicators.price

        return snap

    def print_price_debug(self, ticker: str) -> PriceDebugSnapshot:
        snap = self.get_price_debug(ticker)
        print(format_price_debug(snap))
        return snap

    def get_batch_prices(self, tickers: List[str]) -> Dict[str, float]:
        """Get current prices for multiple tickers (adjusted latest Close)."""
        prices: Dict[str, float] = {}
        for t in tickers:
            try:
                data = self.get_data(t, "5d", "1d")
                if not data.empty:
                    price, _ = resolve_current_price(data)
                    if price is not None:
                        prices[t] = price
            except Exception as e:
                logger.warning("Price fetch failed for %s: %s", t, safe_log_message(str(e)[:120]))
            time.sleep(0.5)
        return prices

    def get_info(self, ticker: str) -> Dict:
        """Get company info."""
        try:
            info: Dict[str, Any] = yf.Ticker(self._yf_symbol(ticker)).info
            return {
                "name": info.get("longName", ticker),
                "sector": info.get("sector", "Technology"),
                "market_cap": info.get("marketCap", 0),
                "pe_ratio": info.get("trailingPE", 0),
                "beta": info.get("beta", 1.0),
            }
        except Exception as e:
            logger.warning("Info fetch failed for %s: %s", ticker, safe_log_message(str(e)[:120]))
            return {"name": ticker, "sector": "Technology", "market_cap": 0, "pe_ratio": 0, "beta": 1.0}
