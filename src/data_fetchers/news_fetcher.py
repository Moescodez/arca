import os
import time
import logging
import json
from typing import List, Dict, Optional
from datetime import datetime, timedelta
import requests

from src.utils.log_sanitize import safe_log_message
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

"""
NewsAPI + VADER Sentiment Fetcher v1.0
Free tier: 100 requests/day
Caches headlines for 1 hour
"""

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".cache")
os.makedirs(CACHE_DIR, exist_ok=True)

CACHE_TTL_SECONDS = 3600  # 1 hour


class NewsDataFetcher:
    """
    Fetches news headlines from NewsAPI and computes aggregate VADER sentiment scores.
    """

    BASE_URL = "https://newsapi.org/v2"

    def __init__(self):
        self._api_key = os.getenv("NEWS_API_KEY", "")
        self._session = requests.Session()
        self._analyzer = SentimentIntensityAnalyzer()

    def _cache_path(self, key: str) -> str:
        """Return filesystem path for a cache key."""
        safe_key = key.replace("/", "_").replace("\\", "_")
        return os.path.join(CACHE_DIR, f"news_{safe_key}.json")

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

    def _request(self, endpoint: str, params: dict) -> Optional[dict]:
        """Make a GET request to NewsAPI with caching."""
        if not self._api_key:
            logger.warning("NEWS_API_KEY not set, skipping NewsAPI request")
            return None

        cache_key = f"{endpoint}_{json.dumps(params, sort_keys=True)}"
        cached = self._read_cache(cache_key)
        if cached is not None:
            return cached

        url = f"{self.BASE_URL}{endpoint}"
        request_params = params.copy()
        request_params["apiKey"] = self._api_key

        try:
            resp = self._session.get(url, params=request_params, timeout=30)
            if resp.status_code == 429:
                logger.warning("NewsAPI rate limit hit (429)")
                return None
            resp.raise_for_status()
            data = resp.json()
            self._write_cache(cache_key, data)
            return data
        except Exception as e:
            logger.warning("NewsAPI request failed: %s", safe_log_message(e))
            return None

    def get_headlines(self, query: str = "SOXL semiconductor", days_back: int = 3) -> List[Dict]:
        """
        Fetch news headlines for a query.
        Returns list of dicts with title, description, source, publishedAt, url.
        """
        from_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
        data = self._request(
            "/everything",
            params={
                "q": query,
                "from": from_date,
                "language": "en",
                "sortBy": "relevancy",
                "pageSize": 20,
            },
        )
        if data and data.get("status") == "ok" and "articles" in data:
            articles = data["articles"]
            return [
                {
                    "title": a.get("title", ""),
                    "description": a.get("description", ""),
                    "source": a.get("source", {}).get("name", ""),
                    "publishedAt": a.get("publishedAt", ""),
                    "url": a.get("url", ""),
                }
                for a in articles
            ]
        return []

    def get_sentiment_score(self, headlines: List[Dict]) -> Dict:
        """
        Compute aggregate VADER sentiment score from a list of headline dicts.
        Returns dict with compound_avg, positive_count, negative_count, neutral_count, signal.
        """
        if not headlines:
            return {
                "compound_avg": 0.0,
                "positive_count": 0,
                "negative_count": 0,
                "neutral_count": 0,
                "signal": "neutral",
                "headlines_analyzed": 0,
            }

        scores = []
        pos = 0
        neg = 0
        neu = 0

        for h in headlines:
            text = f"{h.get('title', '')} {h.get('description', '')}"
            vs = self._analyzer.polarity_scores(text)
            compound = vs["compound"]
            scores.append(compound)
            if compound >= 0.05:
                pos += 1
            elif compound <= -0.05:
                neg += 1
            else:
                neu += 1

        avg = round(sum(scores) / len(scores), 3) if scores else 0.0

        if avg >= 0.1:
            signal = "bullish"
        elif avg <= -0.1:
            signal = "bearish"
        else:
            signal = "neutral"

        return {
            "compound_avg": avg,
            "positive_count": pos,
            "negative_count": neg,
            "neutral_count": neu,
            "signal": signal,
            "headlines_analyzed": len(headlines),
        }

    def fetch_headlines(self, ticker: str, *, limit: int = 8, days_back: int = 7) -> List[Dict]:
        """Ticker-scoped headlines for research desks (NewsAPI when key is set)."""
        sym = (ticker or "").upper().strip()
        if not sym:
            return []
        query = f"{sym} stock"
        raw = self.get_headlines(query=query, days_back=days_back)
        out: List[Dict] = []
        for article in raw[:limit]:
            title = str(article.get("title") or "").strip()
            if not title:
                continue
            sentiment = self.get_sentiment_score([article]).get("signal", "neutral")
            out.append(
                {
                    "headline": title,
                    "title": title,
                    "description": article.get("description") or "",
                    "source": article.get("source") or "NewsAPI",
                    "publishedAt": article.get("publishedAt"),
                    "datetime": article.get("publishedAt"),
                    "url": article.get("url"),
                    "sentiment": sentiment,
                    "category": "news",
                }
            )
        return out


# Backwards-compatible alias used by multi_source_fetcher.
NewsFetcher = NewsDataFetcher
