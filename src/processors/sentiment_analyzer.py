from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from typing import Dict, List, Optional
import requests
import time
from datetime import datetime, timedelta
import random
import os

from configs.scan_performance import (
    SCAN_NEWS_REQUEST_TIMEOUT_SEC,
    SCAN_SENTIMENT_TICKER_TIMEOUT_SEC,
)
from src.config.settings import TEST_MODE, FINNHUB_API_KEY, NEWS_API_KEY
from src.utils.log_sanitize import safe_log_message
from src.utils.time_bounded import call_with_timeout

"""
Sentiment Analysis Engine
News sentiment scoring for SOXL holdings.

Production scans use real Finnhub and/or NewsAPI data when keys are configured.
When data is unavailable, returns neutral with data_status=missing (never random mock).
Mock sentiment is available only in TEST_MODE for unit tests.
"""


class SentimentAnalyzer:
    def __init__(self):
        self.vader = SentimentIntensityAnalyzer()
        self.finnhub_key = FINNHUB_API_KEY or os.getenv("FINNHUB_API_KEY", "")
        self.news_api_key = NEWS_API_KEY or os.getenv("NEWS_API_KEY", "")

    def _score_text(self, text: str) -> float:
        """Score a single text string using VADER."""
        if not text or len(text) < 10:
            return 0.0
        scores = self.vader.polarity_scores(text)
        return scores['compound']

    def _signal_from_score(self, score: float) -> str:
        if score > 0.25:
            return 'bullish'
        if score < -0.25:
            return 'bearish'
        return 'neutral'

    def get_news_sentiment(self, ticker: str) -> Dict:
        """Fetch news from Finnhub and score headlines."""
        if not self.finnhub_key:
            return {'score': 0.0, 'mentions': 0, 'source': 'missing', 'data_status': 'missing'}

        try:
            today = datetime.now().strftime('%Y-%m-%d')
            yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

            url = (
                f"https://finnhub.io/api/v1/company-news?symbol={ticker}"
                f"&from={yesterday}&to={today}&token={self.finnhub_key}"
            )
            with requests.get(url, timeout=SCAN_NEWS_REQUEST_TIMEOUT_SEC) as response:
                news = response.json()

            if not news or len(news) == 0:
                return {'score': 0.0, 'mentions': 0, 'source': 'finnhub_news_empty', 'data_status': 'available'}

            total_score = 0.0
            articles = news[:10]
            for article in articles:
                headline = article.get('headline', '')
                summary = article.get('summary', '')
                text = f"{headline} {summary}"
                total_score += self._score_text(text)

            avg_score = total_score / len(articles)

            return {
                'score': round(avg_score, 3),
                'mentions': len(articles),
                'source': 'finnhub_news',
                'data_status': 'available',
            }

        except Exception as e:
            print(f"   ⚠️  News error for {ticker}: {safe_log_message(e)}")
            return {'score': 0.0, 'mentions': 0, 'source': 'news_error', 'data_status': 'missing'}

    def get_newsapi_sentiment(self, ticker: str) -> Dict:
        """Fetch headlines from NewsAPI and score with VADER."""
        if not self.news_api_key:
            return {'score': 0.0, 'mentions': 0, 'source': 'missing', 'data_status': 'missing'}

        try:
            url = f"{self.BASE_URL if hasattr(self, 'BASE_URL') else 'https://newsapi.org/v2'}/everything"
            params = {
                'q': ticker,
                'language': 'en',
                'sortBy': 'publishedAt',
                'pageSize': 10,
                'from': (datetime.now() - timedelta(days=2)).strftime('%Y-%m-%d'),
                'apiKey': self.news_api_key,
            }
            with requests.get(url, params=params, timeout=SCAN_NEWS_REQUEST_TIMEOUT_SEC) as response:
                if response.status_code != 200:
                    return {'score': 0.0, 'mentions': 0, 'source': 'newsapi_error', 'data_status': 'missing'}
                articles = response.json().get('articles', [])
            if not articles:
                return {'score': 0.0, 'mentions': 0, 'source': 'newsapi_empty', 'data_status': 'available'}

            total_score = 0.0
            for article in articles:
                text = f"{article.get('title', '')} {article.get('description', '')}"
                total_score += self._score_text(text)

            avg_score = total_score / len(articles)
            return {
                'score': round(avg_score, 3),
                'mentions': len(articles),
                'source': 'newsapi',
                'data_status': 'available',
            }
        except Exception as e:
            print(f"   ⚠️  NewsAPI error for {ticker}: {safe_log_message(e)}")
            return {'score': 0.0, 'mentions': 0, 'source': 'newsapi_error', 'data_status': 'missing'}

    def get_mock_sentiment(self, ticker: str) -> Dict:
        """Generate mock sentiment for tests only (TEST_MODE)."""
        random.seed(hash(ticker) % 1000)
        score = round(random.uniform(-0.5, 0.5), 3)
        signal = self._signal_from_score(score)

        return {
            'combined': score,
            'reddit': {'score': score, 'mentions': 5, 'source': 'mock'},
            'news': {'score': score, 'mentions': 3, 'source': 'mock'},
            'signal': signal,
            'strength': abs(score),
            'data_status': 'mock',
        }

    def _missing_sentiment(self, ticker: str) -> Dict:
        """Neutral placeholder when no sentiment APIs are configured."""
        return {
            'combined': 0.0,
            'reddit': {'score': 0.0, 'mentions': 0, 'source': 'missing'},
            'news': {'score': 0.0, 'mentions': 0, 'source': 'missing'},
            'signal': 'neutral',
            'strength': 0.0,
            'data_status': 'missing',
            'notes': 'No Finnhub or NewsAPI key configured; sentiment not used in scoring',
        }

    def _skipped_sentiment(self, ticker: str) -> Dict:
        """Neutral placeholder when --no-news skips sentiment/news fetching."""
        return {
            'combined': 0.0,
            'reddit': {'score': 0.0, 'mentions': 0, 'source': 'skipped'},
            'news': {'score': 0.0, 'mentions': 0, 'source': 'skipped'},
            'finnhub': {'score': 0.0, 'mentions': 0, 'source': 'skipped', 'data_status': 'skipped'},
            'newsapi': {'score': 0.0, 'mentions': 0, 'source': 'skipped', 'data_status': 'skipped'},
            'signal': 'neutral',
            'strength': 0.0,
            'data_status': 'skipped',
            'notes': 'Skipped via --no-news',
        }

    def get_combined_sentiment(self, ticker: str, *, allow_mock: bool = False) -> Dict:
        """
        Combine Finnhub and NewsAPI sentiment when available.

        Returns neutral with data_status=missing when keys are absent.
        Mock data is only returned when TEST_MODE or allow_mock=True.
        """
        if allow_mock or TEST_MODE:
            return self.get_mock_sentiment(ticker)

        finnhub = self.get_news_sentiment(ticker)
        newsapi = self.get_newsapi_sentiment(ticker)

        sources = [finnhub, newsapi]
        available = [s for s in sources if s.get('data_status') == 'available' and s.get('mentions', 0) > 0]

        if not available:
            both_missing = (
                finnhub.get('source') == 'missing'
                and newsapi.get('source') == 'missing'
            )
            if both_missing:
                return self._missing_sentiment(ticker)

            # Keys present but no articles — still real fetch, neutral score
            return {
                'combined': 0.0,
                'reddit': {'score': 0.0, 'mentions': 0, 'source': 'not_configured'},
                'news': finnhub if finnhub.get('data_status') == 'available' else newsapi,
                'signal': 'neutral',
                'strength': 0.0,
                'data_status': 'available',
                'notes': 'News APIs configured but no recent headlines',
            }

        combined_score = sum(s['score'] for s in available) / len(available)
        combined_score = round(combined_score, 3)

        return {
            'combined': combined_score,
            'reddit': {'score': 0.0, 'mentions': 0, 'source': 'not_configured'},
            'news': finnhub if finnhub in available else newsapi,
            'finnhub': finnhub,
            'newsapi': newsapi,
            'signal': self._signal_from_score(combined_score),
            'strength': abs(combined_score),
            'data_status': 'available',
        }

    def batch_sentiment(
        self,
        tickers: List[str],
        *,
        quiet: bool = False,
        skip_news: bool = False,
    ) -> Dict[str, Dict]:
        """Get sentiment for multiple tickers."""
        if skip_news:
            return {ticker: self._skipped_sentiment(ticker) for ticker in tickers}

        results = {}
        for ticker in tickers:
            sent = call_with_timeout(
                lambda t=ticker: self.get_combined_sentiment(t),
                SCAN_SENTIMENT_TICKER_TIMEOUT_SEC,
                default=None,
            )
            if sent is None:
                sent = {
                    **self._missing_sentiment(ticker),
                    "notes": "Sentiment fetch timed out — news skipped for this ticker",
                    "data_status": "missing",
                }
                if quiet:
                    print(f"   ⚠️  Sentiment timeout for {ticker} — skipped")
            status = sent.get("data_status", "unknown")
            if not quiet:
                print(f"📊 Sentiment for {ticker}... [{status}]")
            results[ticker] = sent
            time.sleep(0.3)
        return results
