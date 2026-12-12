"""
Catalyst Research Engine — automated document/catalyst intelligence config.

Replaces manual Quartr as primary source; Quartr CSV remains optional override.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALYST_RESEARCH_CACHE_DIR = REPO_ROOT / "data" / "cache" / "catalyst_research"

# Source priority (lower = higher priority when merging fields).
SOURCE_PRIORITY = {
    "quartr_manual": 1,
    "sec_edgar": 2,
    "finnhub_eps": 3,
    "finnhub_news": 4,
    "alpha_vantage": 5,
    "catalyst_intelligence": 6,
}

SOURCE_QUARTR_MANUAL = "quartr_manual"
SOURCE_SEC_EDGAR = "sec_edgar"
SOURCE_FINNHUB = "finnhub"
SOURCE_FINNHUB_NEWS = "finnhub_news"
SOURCE_ALPHA_VANTAGE = "alpha_vantage"
SOURCE_MERGED = "catalyst_research_merged"

# Cache TTL seconds
SEC_CONTEXT_TTL = 6 * 3600
FINNHUB_NEWS_TTL = 3 * 3600
ENGINE_RESULT_TTL = 2 * 3600

# Confidence labels
CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"

# Minimum headline count to treat news as contributing context
MIN_NEWS_HEADLINES = 1

MANAGEMENT_TONE_LABELS = ("Bullish", "Neutral", "Defensive", "Concerning", "Unknown")
EARNINGS_QUALITY_LABELS = ("Strong", "Mixed", "Weak", "Unknown")
