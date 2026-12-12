import os
import time
import logging
from typing import Dict, Optional
import pandas as pd
import requests

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.utils.log_sanitize import safe_log_message

"""
Polygon.io Data Fetcher v1.0
Free tier: 5 API calls/min — enforced with 12s sleep
Falls back to Yahoo Finance on rate limit, auth failure, or missing key
"""

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_AUTH_FAIL_CODES = frozenset({401, 403})
_LOGGED_DISABLE: set[str] = set()


class PolygonDataFetcher:
    """
    Fetches real-time quotes, intraday bars, and daily bars from Polygon.io / Massive.com.
    Falls back to YahooDataFetcher if API key is missing, disabled, or rate limited.
    """

    RATE_LIMIT_DELAY = 12  # seconds between calls for free tier (5/min)

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        source_name: str = "polygon",
    ):
        self._api_key = (api_key or os.getenv("POLYGON_API_KEY", "") or "").strip()
        self.BASE_URL = (base_url or "https://api.polygon.io").rstrip("/")
        self._source_name = source_name
        self._last_call_time = 0.0
        self._yahoo = YahooDataFetcher()
        self._session = requests.Session()
        self._disabled = False
        self._disable_reason: Optional[str] = None
        if self._api_key:
            self._probe_auth_once()

    @property
    def is_disabled(self) -> bool:
        return self._disabled or not self._api_key

    @property
    def disable_reason(self) -> Optional[str]:
        return self._disable_reason

    def _log_disabled_once(self) -> None:
        key = f"{self._source_name}:{self._disable_reason}"
        if key in _LOGGED_DISABLE:
            return
        _LOGGED_DISABLE.add(key)
        if self._disable_reason == "rate_limited":
            logger.warning(
                "%s rate limit (429) — using Yahoo for remaining tickers this scan",
                self._source_name,
            )
        else:
            logger.info(
                "%s API disabled (%s) — using Yahoo for quotes without per-ticker retries",
                self._source_name,
                self._disable_reason or "no_key",
            )

    def _probe_auth_once(self) -> None:
        """Single lightweight probe; disable on auth/forbidden to avoid spamming each ticker."""
        if not self._api_key:
            self._disabled = True
            self._disable_reason = "missing_key"
            return
        url = f"{self.BASE_URL}/v2/aggs/ticker/SPY/prev"
        try:
            resp = self._session.get(
                url,
                params={"apiKey": self._api_key},
                timeout=15,
            )
            if resp.status_code in _AUTH_FAIL_CODES:
                self._disabled = True
                self._disable_reason = f"http_{resp.status_code}"
                self._log_disabled_once()
                return
            if resp.status_code == 429:
                self._disabled = True
                self._disable_reason = "rate_limited"
                self._log_disabled_once()
                return
            resp.raise_for_status()
        except Exception as exc:
            msg = safe_log_message(str(exc)[:120]).lower()
            if "403" in msg or "401" in msg or "forbidden" in msg:
                self._disabled = True
                self._disable_reason = "auth_error"
                self._log_disabled_once()

    def _enforce_rate_limit(self):
        """Sleep to respect free-tier rate limits."""
        if self.is_disabled:
            return
        elapsed = time.time() - self._last_call_time
        if elapsed < self.RATE_LIMIT_DELAY:
            sleep_time = self.RATE_LIMIT_DELAY - elapsed
            time.sleep(sleep_time)
        self._last_call_time = time.time()

    def _request(self, endpoint: str, params: Optional[dict] = None) -> Optional[dict]:
        """Make a rate-limited GET request to Polygon.io."""
        if not self._api_key:
            return None
        if self._disabled:
            return None

        self._enforce_rate_limit()
        url = f"{self.BASE_URL}{endpoint}"
        request_params = params.copy() if params else {}
        request_params["apiKey"] = self._api_key

        try:
            resp = self._session.get(url, params=request_params, timeout=30)
            if resp.status_code == 429:
                if not self._disabled:
                    self._disabled = True
                    self._disable_reason = "rate_limited"
                    self._log_disabled_once()
                return None
            if resp.status_code in _AUTH_FAIL_CODES:
                self._disabled = True
                self._disable_reason = f"http_{resp.status_code}"
                self._log_disabled_once()
                return None
            resp.raise_for_status()
            data = resp.json()
            if data.get("status") == "ERROR":
                err = str(data.get("error") or "")
                if "not authorized" in err.lower() or "invalid" in err.lower():
                    self._disabled = True
                    self._disable_reason = "api_error"
                    self._log_disabled_once()
                else:
                    logger.warning("%s API error: %s", self._source_name, safe_log_message(err))
                return None
            return data
        except Exception as e:
            msg = safe_log_message(str(e))
            if any(code in msg for code in ("403", "401", "Forbidden")):
                self._disabled = True
                self._disable_reason = "request_forbidden"
                self._log_disabled_once()
                return None
            logger.warning("%s request failed: %s", self._source_name, msg)
            return None

    def get_realtime_quote(self, ticker: str) -> Dict:
        """Return dict with bid, ask, last, volume, timestamp. Falls back to Yahoo."""
        if self.is_disabled:
            return self._yahoo_quote_fallback(ticker, reason=self._disable_reason or "polygon_disabled")

        data = self._request(f"/v2/snapshot/locale/us/markets/stocks/tickers/{ticker}")
        if data and "ticker" in data:
            ticker_data = data["ticker"]
            day_data = ticker_data.get("day", {})
            prev_day = ticker_data.get("prevDay", {})
            last_quote = ticker_data.get("lastQuote", {})
            last_trade = ticker_data.get("lastTrade", {})
            return {
                "ticker": ticker,
                "bid": last_quote.get("p", 0.0),
                "ask": last_quote.get("P", 0.0),
                "last": last_trade.get("p", day_data.get("c", 0.0)),
                "volume": day_data.get("v", prev_day.get("v", 0)),
                "timestamp": last_trade.get("t", 0),
                "source": self._source_name,
            }

        return self._yahoo_quote_fallback(ticker, reason="polygon_empty_response")

    def _yahoo_quote_fallback(self, ticker: str, *, reason: str) -> Dict:
        try:
            yq = self._yahoo.get_live_quote(ticker)
            price = yq.get("price")
            if price and float(price) > 0:
                return {
                    "ticker": ticker,
                    "bid": float(price),
                    "ask": float(price),
                    "last": float(price),
                    "volume": 0,
                    "timestamp": 0,
                    "source": "yahoo_quote_fallback",
                    "fallback_reason": reason,
                }
            yf_data = self._yahoo.get_data(ticker, "5d", "1d")
            if not yf_data.empty:
                last_close = float(yf_data["Close"].iloc[-1])
                return {
                    "ticker": ticker,
                    "bid": last_close,
                    "ask": last_close,
                    "last": last_close,
                    "volume": int(yf_data["Volume"].iloc[-1]),
                    "timestamp": 0,
                    "source": "yahoo_fallback",
                    "fallback_reason": reason,
                }
        except Exception as e:
            logger.debug(
                "Yahoo quote fallback failed for %s: %s",
                ticker,
                safe_log_message(str(e)[:80]),
            )

        return {
            "ticker": ticker,
            "bid": 0.0,
            "ask": 0.0,
            "last": 0.0,
            "volume": 0,
            "timestamp": 0,
            "source": "failed",
            "fallback_reason": reason,
        }

    def get_intraday_bars(self, ticker: str, timespan: str = "minute", multiplier: int = 1, limit: int = 100) -> pd.DataFrame:
        """Fetch intraday OHLCV bars. Falls back to Yahoo equivalent interval."""
        if self.is_disabled:
            interval = "1m" if timespan == "minute" and multiplier == 1 else "5m"
            return self._yahoo.get_data(ticker, "5d", interval)

        data = self._request(
            f"/v2/aggs/ticker/{ticker}/range/{multiplier}/{timespan}/2024-01-01/2099-12-31",
            params={"limit": limit, "sort": "desc"},
        )
        if data and "results" in data:
            df = pd.DataFrame(data["results"])
            df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume", "t": "Timestamp"}, inplace=True)
            df["Timestamp"] = pd.to_datetime(df["Timestamp"], unit="ms")
            df.set_index("Timestamp", inplace=True)
            return df.sort_index()

        interval = "1m" if timespan == "minute" and multiplier == 1 else "5m"
        return self._yahoo.get_data(ticker, "5d", interval)

    def get_daily_bars(self, ticker: str, days: int = 30) -> pd.DataFrame:
        """Fetch daily OHLCV bars for backfill. Falls back to Yahoo."""
        if self.is_disabled:
            period = "1mo" if days <= 30 else "3mo" if days <= 90 else "1y"
            return self._yahoo.get_data(ticker, period, "1d")

        data = self._request(
            f"/v2/aggs/ticker/{ticker}/range/1/day/2024-01-01/2099-12-31",
            params={"limit": days, "sort": "desc"},
        )
        if data and "results" in data:
            df = pd.DataFrame(data["results"])
            df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume", "t": "Timestamp"}, inplace=True)
            df["Timestamp"] = pd.to_datetime(df["Timestamp"], unit="ms")
            df.set_index("Timestamp", inplace=True)
            return df.sort_index()

        period = "1mo" if days <= 30 else "3mo" if days <= 90 else "1y"
        return self._yahoo.get_data(ticker, period, "1d")
