"""
Phase H — Company evaluation thresholds and ETF registry.
"""

from __future__ import annotations

from configs.settings import ETF_WATCHLIST, INDEX_ETFS, SCAN_GROUP_MARKET_CONTEXT, SCAN_GROUP_PRIMARY_LEVERAGED

# Known ETFs / indices — foundation scoring not applicable.
KNOWN_ETF_TICKERS = frozenset(
    set(INDEX_ETFS.keys())
    | set(ETF_WATCHLIST.keys())
    | set(SCAN_GROUP_PRIMARY_LEVERAGED)
    | set(SCAN_GROUP_MARKET_CONTEXT)
    | {
        "SOXL", "SOXS", "TQQQ", "SQQQ", "SPXL", "SPXS", "UPRO", "SPXU",
        "LABU", "LABD", "FNGU", "FNGD", "TECL", "TECS", "SMH", "SOXX",
        "XLE", "XLF", "XLK", "XLU", "IWM", "DIA", "VIXY", "UVXY",
    }
)

COMPANY_EVAL_LABELS = (
    "Elite Foundation",
    "Strong Foundation",
    "Good Speculative",
    "Neutral",
    "Neutral / Needs Proof",
    "Weak Foundation",
    "Avoid / Broken Story",
    "Missing Data",
    "ETF / Foundation N/A",
)

LABEL_SCORE_THRESHOLDS = (
    ("Strong Foundation", 75.0),
    ("Good Speculative", 60.0),
    ("Neutral", 45.0),
    ("Weak Foundation", 30.0),
)

SECTOR_QUALITY = {
    "Technology": 12.0,
    "Healthcare": 10.0,
    "Financial Services": 8.0,
    "Industrials": 8.0,
    "Consumer Cyclical": 7.0,
    "Communication Services": 7.0,
    "Energy": 5.0,
    "Utilities": 4.0,
    "Real Estate": 4.0,
    "Basic Materials": 5.0,
    "Consumer Defensive": 6.0,
}

COMPANY_WATCHLIST_BONUS = {
    "Elite Foundation": 9.0,
    "Strong Foundation": 8.0,
    "Good Speculative": 5.0,
    "Neutral": 0.0,
    "Neutral / Needs Proof": 0.0,
    "Weak Foundation": -8.0,
    "Avoid / Broken Story": -12.0,
    "Missing Data": 0.0,
    "ETF / Foundation N/A": 0.0,
}

COMPANY_OPPORTUNITY_ADJUST = {
    "Elite Foundation": 4.0,
    "Strong Foundation": 3.0,
    "Good Speculative": 1.0,
    "Neutral": 0.0,
    "Neutral / Needs Proof": 0.0,
    "Weak Foundation": -5.0,
    "Avoid / Broken Story": -10.0,
    "Missing Data": 0.0,
    "ETF / Foundation N/A": 0.0,
}
