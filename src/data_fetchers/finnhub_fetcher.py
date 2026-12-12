import os
import time
import logging
import json
from typing import List, Dict, Optional
from datetime import datetime, timedelta
import pandas as pd
import requests

from src.utils.log_sanitize import safe_log_message

"""
Finnhub Earnings & Company Data Fetcher v1.0
Free tier: 60 calls/min
Caches results for 6 hours to respect rate limits
"""

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".cache")
os.makedirs(CACHE_DIR, exist_ok=True)

CACHE_TTL_SECONDS = 6 * 3600  # 6 hours


class FinnhubDataFetcher:
    """
    Fetches earnings calendar, EPS surprises, and company profiles from Finnhub.
    """

    BASE_URL = "https://finnhub.io/api/v1"
    RATE_LIMIT_DELAY = 1.1  # ~55 calls/min sustained to stay under 60/min

    def __init__(self):
        self._api_key = os.getenv("FINNHUB_API_KEY", "")
        self._last_call_time = 0.0
        self._session = requests.Session()

    def _enforce_rate_limit(self):
        """Sleep to respect rate limits."""
        elapsed = time.time() - self._last_call_time
        if elapsed < self.RATE_LIMIT_DELAY:
            time.sleep(self.RATE_LIMIT_DELAY - elapsed)
        self._last_call_time = time.time()

    def _cache_path(self, key: str) -> str:
        """Return filesystem path for a cache key."""
        safe_key = key.replace("/", "_").replace("\\", "_")
        return os.path.join(CACHE_DIR, f"finnhub_{safe_key}.json")

    def _read_cache(self, key: str) -> Optional[dict]:
        """Read cached JSON if it exists and is not expired."""
        path = self._cache_path(key)
        if not os.path.exists(path):
            return None
        try:
            mtime = os.path.getmtime(path)
            if time.time() - mtime > CACHE_TTL_SECONDS:
                return None
            with open(path, "r") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Cache read failed for {key}: {e}")
            return None

    def _write_cache(self, key: str, data: dict):
        """Write data to cache."""
        path = self._cache_path(key)
        try:
            with open(path, "w") as f:
                json.dump(data, f)
        except Exception as e:
            logger.warning(f"Cache write failed for {key}: {e}")

    def _request(self, endpoint: str, params: Optional[dict] = None) -> Optional[dict]:
        """Make a rate-limited GET request to Finnhub."""
        if not self._api_key:
            logger.warning("FINNHUB_API_KEY not set, skipping Finnhub request")
            return None

        cache_key = f"{endpoint}_{json.dumps(params or {}, sort_keys=True)}"
        cached = self._read_cache(cache_key)
        if cached is not None:
            return cached

        self._enforce_rate_limit()
        url = f"{self.BASE_URL}{endpoint}"
        request_params = params.copy() if params else {}
        request_params["token"] = self._api_key

        try:
            resp = self._session.get(url, params=request_params, timeout=30)
            if resp.status_code == 429:
                logger.warning("Finnhub rate limit hit (429)")
                return None
            resp.raise_for_status()
            data = resp.json()
            self._write_cache(cache_key, data)
            return data
        except Exception as e:
            logger.warning("Finnhub request failed: %s", safe_log_message(e))
            return None

    def get_earnings_calendar(self, ticker: str, from_date: str, to_date: str) -> List[Dict]:
        """
        Fetch earnings calendar for a ticker between from_date and to_date (YYYY-MM-DD).
        Returns list of dicts with date, epsEstimate, epsActual, revenueEstimate, etc.
        """
        data = self._request(
            "/calendar/earnings",
            params={"symbol": ticker, "from": from_date, "to": to_date},
        )
        if data and "earningsCalendar" in data:
            return data["earningsCalendar"]
        return []

    def get_eps_surprise(self, ticker: str) -> pd.DataFrame:
        """
        Fetch EPS surprise history for a ticker.
        Returns DataFrame with actual, estimate, and surprise %.
        """
        data = self._request(
            "/stock/earnings",
            params={"symbol": ticker},
        )
        if not data:
            return pd.DataFrame()

        rows = []
        for item in data:
            actual = item.get("actual")
            estimate = item.get("estimate")
            surprise_pct = 0.0
            if actual is not None and estimate is not None and estimate != 0:
                surprise_pct = round((actual - estimate) / abs(estimate) * 100, 2)
            rows.append({
                "period": item.get("period", ""),
                "actual": actual,
                "estimate": estimate,
                "surprise_pct": surprise_pct,
                "surprise": item.get("surprise"),
            })
        return pd.DataFrame(rows)

    def get_company_news(self, ticker: str, from_date: str, to_date: str) -> List[Dict]:
        """
        Fetch company news headlines between from_date and to_date (YYYY-MM-DD).
        Returns list of article dicts with headline, summary, datetime, source, url.
        """
        data = self._request(
            "/company-news",
            params={"symbol": ticker, "from": from_date, "to": to_date},
        )
        if isinstance(data, list):
            return data
        return []

    def get_company_profile(self, ticker: str) -> Dict:
        """
        Fetch company profile: sector, industry, market cap.
        Returns dict with safe defaults on failure.
        """
        data = self._request(f"/stock/profile2", params={"symbol": ticker})
        if data:
            return {
                "ticker": ticker,
                "name": data.get("name", ticker),
                "sector": data.get("finnhubIndustry", data.get("sector", "Technology")),
                "industry": data.get("industry", ""),
                "market_cap": data.get("marketCapitalization", 0),
                "country": data.get("country", ""),
                "ipo": data.get("ipo", ""),
                "source": "finnhub",
            }
        return {
            "ticker": ticker,
            "name": ticker,
            "sector": "Technology",
            "industry": "",
            "market_cap": 0,
            "country": "",
            "ipo": "",
            "source": "failed",
        }
