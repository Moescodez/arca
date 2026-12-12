"""
Earnings Intelligence — automated Quartr replacement configuration.

Builds full earnings-call-equivalent documents from SEC, Finnhub, news,
fundamentals, and optional manual CSV override. No Quartr API required.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EARNINGS_INTEL_CACHE_DIR = REPO_ROOT / "data" / "cache" / "earnings_intelligence"
EARNINGS_INTEL_STORE = EARNINGS_INTEL_CACHE_DIR / "store.json"

SOURCE_MANUAL = "manual_override"
SOURCE_EARNINGS_INTEL = "earnings_intelligence"
SOURCE_SEC = "sec_edgar"
SOURCE_FINNHUB = "finnhub"
SOURCE_FINNHUB_NEWS = "finnhub_news"
SOURCE_ALPHA_VANTAGE = "alpha_vantage"
SOURCE_TV_MIRROR = "tv_equivalent"

SOURCE_PRIORITY = {
    SOURCE_MANUAL: 1,
    SOURCE_SEC: 2,
    SOURCE_FINNHUB: 3,
    SOURCE_FINNHUB_NEWS: 4,
    SOURCE_ALPHA_VANTAGE: 5,
    SOURCE_TV_MIRROR: 6,
}

ENGINE_RESULT_TTL = 2 * 3600
FINNHUB_NEWS_TTL = 3 * 3600
SEC_CONTEXT_TTL = 6 * 3600

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"

MIN_NEWS_HEADLINES = 1

MANAGEMENT_TONE_LABELS = ("Bullish", "Neutral", "Defensive", "Concerning", "Unknown")
EARNINGS_QUALITY_LABELS = ("Strong", "Mixed", "Weak", "Unknown")
TRANSCRIPT_CONFIDENCE_LABELS = ("high", "medium", "low", "none")
