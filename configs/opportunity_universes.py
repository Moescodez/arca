"""
Phase 16 — Multi-universe opportunity scanner definitions.

Research-only — configurable ticker universes and category metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from configs.settings import (
    SCAN_GROUP_MARKET_CONTEXT,
    SCAN_GROUP_PRIMARY_LEVERAGED,
    SCAN_GROUP_SEMICONDUCTOR_LEADERS,
    soxl_focused_tickers,
)

# ---------------------------------------------------------------------------
# Display categories (console sections + JSON grouping keys)
# ---------------------------------------------------------------------------

CATEGORY_TOP_OPPORTUNITIES = "Trade-Ready Opportunities"
CATEGORY_TRADE_READY = "Trade-Ready Opportunities"
CATEGORY_WATCHLIST = "Watchlist Candidates"
CATEGORY_BLOCKED = "Blocked But Interesting"
CATEGORY_OPTIONS = "Options Ideas To Monitor"
CATEGORY_AI_SEMIS = "AI & Semiconductors"
CATEGORY_MEGA_CAP_TECH = "Mega-Cap Tech"
CATEGORY_HEALTHCARE = "Healthcare"
CATEGORY_FINANCIALS = "Financials"
CATEGORY_ENERGY = "Energy"
CATEGORY_MATERIALS = "Materials"
CATEGORY_INDUSTRIALS = "Industrials"
CATEGORY_CONSUMER_DISC = "Consumer Discretionary"
CATEGORY_CONSUMER_STAPLES = "Consumer Staples"
CATEGORY_COMM_SERVICES = "Communication Services"
CATEGORY_UTILITIES = "Utilities"
CATEGORY_REAL_ESTATE = "Real Estate"
CATEGORY_ETFS_LEVERAGED = "ETFs & Leveraged ETFs"
CATEGORY_HIGH_BETA = "High-Beta / Momentum"
CATEGORY_BEATEN_DOWN = "Beaten-Down / Discount Zone"
CATEGORY_BULLISH_CONTINUATION = "Bullish Continuation"
CATEGORY_BEARISH_CONTINUATION = "Bearish Continuation"
CATEGORY_CUSTOM = "Custom Watchlist"
CATEGORY_PLTR_DRIVERS = "PLTR Driver Universe"
CATEGORY_AVOID = "Avoid / Weak Setups"
CATEGORY_BACKTEST = "Backtest Accuracy"

CONSOLE_CATEGORY_ORDER: List[str] = [
    CATEGORY_TRADE_READY,
    CATEGORY_WATCHLIST,
    CATEGORY_BLOCKED,
    CATEGORY_OPTIONS,
    CATEGORY_AI_SEMIS,
    CATEGORY_MEGA_CAP_TECH,
    CATEGORY_HEALTHCARE,
    CATEGORY_FINANCIALS,
    CATEGORY_ENERGY,
    CATEGORY_MATERIALS,
    CATEGORY_INDUSTRIALS,
    CATEGORY_CONSUMER_DISC,
    CATEGORY_CONSUMER_STAPLES,
    CATEGORY_COMM_SERVICES,
    CATEGORY_UTILITIES,
    CATEGORY_REAL_ESTATE,
    CATEGORY_ETFS_LEVERAGED,
    CATEGORY_HIGH_BETA,
    CATEGORY_BEATEN_DOWN,
    CATEGORY_BULLISH_CONTINUATION,
    CATEGORY_BEARISH_CONTINUATION,
    CATEGORY_CUSTOM,
    CATEGORY_AVOID,
    CATEGORY_BACKTEST,
]

EXCEL_SHEET_ORDER: List[Tuple[str, str]] = [
    ("High-Quality Candidates", CATEGORY_TRADE_READY),
    ("Watchlist Candidates", CATEGORY_WATCHLIST),
    ("Blocked Interesting", CATEGORY_BLOCKED),
    ("Options Ideas", CATEGORY_OPTIONS),
    ("AI Semiconductors", CATEGORY_AI_SEMIS),
    ("Mega Cap Tech", CATEGORY_MEGA_CAP_TECH),
    ("Healthcare", CATEGORY_HEALTHCARE),
    ("Financials", CATEGORY_FINANCIALS),
    ("Energy", CATEGORY_ENERGY),
    ("Materials", CATEGORY_MATERIALS),
    ("Industrials", CATEGORY_INDUSTRIALS),
    ("Consumer", f"{CATEGORY_CONSUMER_DISC}|{CATEGORY_CONSUMER_STAPLES}"),
    ("ETFs Leveraged", CATEGORY_ETFS_LEVERAGED),
    ("High Beta Momentum", CATEGORY_HIGH_BETA),
    ("Beaten Down Discount", CATEGORY_BEATEN_DOWN),
    ("Bullish Continuation", CATEGORY_BULLISH_CONTINUATION),
    ("Bearish Continuation", CATEGORY_BEARISH_CONTINUATION),
    ("Avoid Weak Setups", CATEGORY_AVOID),
    ("Backtest Accuracy", CATEGORY_BACKTEST),
]

OPPORTUNITY_UNIVERSE_KEYS = (
    "soxl_focus",
    "ai_semiconductors",
    "mega_cap_tech",
    "healthcare",
    "financials",
    "energy",
    "materials",
    "industrials",
    "consumer_discretionary",
    "consumer_staples",
    "communication_services",
    "utilities",
    "real_estate",
    "etfs_leveraged",
    "high_beta_momentum",
    "beaten_down_discount",
    "custom",
    "opportunity_scan",
    "pltr_drivers",
)

DEFAULT_OPPORTUNITY_UNIVERSE_KEYS = (
    "ai_semiconductors",
    "mega_cap_tech",
    "healthcare",
    "financials",
    "energy",
    "materials",
    "industrials",
    "consumer_discretionary",
    "consumer_staples",
    "communication_services",
    "utilities",
    "real_estate",
    "etfs_leveraged",
    "high_beta_momentum",
    "beaten_down_discount",
)

UNIVERSE_LABELS: Dict[str, str] = {
    "soxl_focus": "Legacy SOXL Focus (use scan-opportunities instead)",
    "ai_semiconductors": "AI & Semiconductors",
    "mega_cap_tech": "Mega-Cap Tech",
    "healthcare": "Healthcare",
    "financials": "Financials",
    "energy": "Energy",
    "materials": "Materials",
    "industrials": "Industrials",
    "consumer_discretionary": "Consumer Discretionary",
    "consumer_staples": "Consumer Staples",
    "communication_services": "Communication Services",
    "utilities": "Utilities",
    "real_estate": "Real Estate",
    "etfs_leveraged": "ETFs & Leveraged ETFs",
    "high_beta_momentum": "High-Beta / Momentum",
    "beaten_down_discount": "Beaten-Down / Discount Zone",
    "custom": "Custom Watchlist",
    "opportunity_scan": "Broad Opportunity Scan",
    "pltr_drivers": "PLTR Driver Universe",
}

# Phase P1 — Palantir ecosystem driver universe (research context, not trade list)
PLTR_DRIVER_PURPOSE = (
    "Tracks companies and sectors that can influence Palantir's business environment. "
    "These names are ecosystem context — not implied trades. "
    "Use to evaluate whether PLTR's partner and end-market backdrop is strong or weak."
)

PLTR_DRIVER_THEME_TAGS: Tuple[str, ...] = (
    "Cloud Infrastructure",
    "Enterprise AI Implementation",
    "Defense / Government AI",
    "Healthcare Expansion",
)

PLTR_DRIVER_GROUPS: Tuple[Dict, ...] = (
    {
        "key": "cloud_infrastructure",
        "label": "Cloud / Infrastructure",
        "tickers": ("ORCL", "MSFT", "AMZN"),
        "theme_tags": ("Cloud Infrastructure",),
    },
    {
        "key": "implementation_consulting",
        "label": "Implementation / Consulting Partners",
        "tickers": ("ACN", "BAH", "LDOS", "SAIC"),
        "theme_tags": ("Enterprise AI Implementation",),
    },
    {
        "key": "defense_government_ai",
        "label": "Defense / Government AI",
        "tickers": ("LMT", "BAH", "LDOS", "SAIC"),
        "theme_tags": ("Defense / Government AI",),
    },
    {
        "key": "commercial_healthcare",
        "label": "Commercial / Healthcare Expansion",
        "tickers": ("HCA",),
        "theme_tags": ("Healthcare Expansion",),
    },
)


def _build_pltr_driver_ticker_themes() -> Dict[str, List[str]]:
    themes: Dict[str, List[str]] = {}
    for group in PLTR_DRIVER_GROUPS:
        for tag in group["theme_tags"]:
            for ticker in group["tickers"]:
                u = ticker.upper()
                bucket = themes.setdefault(u, [])
                if tag not in bucket:
                    bucket.append(tag)
    return themes


PLTR_DRIVER_TICKER_THEMES: Dict[str, List[str]] = _build_pltr_driver_ticker_themes()

# Per-ticker metadata: sector, themes (list), primary category for universe scans
TICKER_PROFILES: Dict[str, Dict] = {
    "NVDA": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "AMD": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "AVGO": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "TSM": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "QCOM": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "MU": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "ASML": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "INTC": {"sector": "Technology", "themes": ["AI & Semiconductors"], "category": CATEGORY_AI_SEMIS},
    "SMH": {"sector": "Semiconductors", "themes": ["AI & Semiconductors", "ETFs & Leveraged ETFs"], "category": CATEGORY_ETFS_LEVERAGED},
    "SOXX": {"sector": "Semiconductors", "themes": ["AI & Semiconductors", "ETFs & Leveraged ETFs"], "category": CATEGORY_ETFS_LEVERAGED},
    "SOXL": {"sector": "Semiconductors", "themes": ["ETFs & Leveraged ETFs"], "category": CATEGORY_ETFS_LEVERAGED},
    "SOXS": {"sector": "Semiconductors", "themes": ["ETFs & Leveraged ETFs"], "category": CATEGORY_ETFS_LEVERAGED},
    "AAPL": {"sector": "Technology", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "MSFT": {"sector": "Technology", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "GOOGL": {"sector": "Communication Services", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "GOOG": {"sector": "Communication Services", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "AMZN": {"sector": "Consumer Discretionary", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "META": {"sector": "Communication Services", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "NFLX": {"sector": "Communication Services", "themes": ["Mega-Cap Tech"], "category": CATEGORY_MEGA_CAP_TECH},
    "PLTR": {"sector": "Technology", "themes": ["AI & Software", "High-Beta / Momentum"], "category": CATEGORY_HIGH_BETA},
    "ORCL": {"sector": "Technology", "themes": ["Cloud Infrastructure"], "category": CATEGORY_PLTR_DRIVERS},
    "ACN": {"sector": "Technology", "themes": ["Enterprise AI Implementation"], "category": CATEGORY_PLTR_DRIVERS},
    "BAH": {"sector": "Industrials", "themes": ["Enterprise AI Implementation", "Defense / Government AI"], "category": CATEGORY_PLTR_DRIVERS},
    "LDOS": {"sector": "Industrials", "themes": ["Enterprise AI Implementation", "Defense / Government AI"], "category": CATEGORY_PLTR_DRIVERS},
    "SAIC": {"sector": "Industrials", "themes": ["Enterprise AI Implementation", "Defense / Government AI"], "category": CATEGORY_PLTR_DRIVERS},
    "LMT": {"sector": "Industrials", "themes": ["Defense / Government AI"], "category": CATEGORY_PLTR_DRIVERS},
    "HCA": {"sector": "Healthcare", "themes": ["Healthcare Expansion"], "category": CATEGORY_PLTR_DRIVERS},
    "UNH": {"sector": "Healthcare", "themes": [], "category": CATEGORY_HEALTHCARE},
    "JNJ": {"sector": "Healthcare", "themes": [], "category": CATEGORY_HEALTHCARE},
    "PFE": {"sector": "Healthcare", "themes": [], "category": CATEGORY_HEALTHCARE},
    "LLY": {"sector": "Healthcare", "themes": [], "category": CATEGORY_HEALTHCARE},
    "JPM": {"sector": "Financials", "themes": [], "category": CATEGORY_FINANCIALS},
    "BAC": {"sector": "Financials", "themes": [], "category": CATEGORY_FINANCIALS},
    "GS": {"sector": "Financials", "themes": [], "category": CATEGORY_FINANCIALS},
    "XOM": {"sector": "Energy", "themes": [], "category": CATEGORY_ENERGY},
    "CVX": {"sector": "Energy", "themes": [], "category": CATEGORY_ENERGY},
    "FCX": {"sector": "Materials", "themes": [], "category": CATEGORY_MATERIALS},
    "NEM": {"sector": "Materials", "themes": [], "category": CATEGORY_MATERIALS},
    "CAT": {"sector": "Industrials", "themes": [], "category": CATEGORY_INDUSTRIALS},
    "DE": {"sector": "Industrials", "themes": [], "category": CATEGORY_INDUSTRIALS},
    "TSLA": {"sector": "Consumer Discretionary", "themes": ["High-Beta / Momentum"], "category": CATEGORY_CONSUMER_DISC},
    "HD": {"sector": "Consumer Discretionary", "themes": [], "category": CATEGORY_CONSUMER_DISC},
    "PG": {"sector": "Consumer Staples", "themes": [], "category": CATEGORY_CONSUMER_STAPLES},
    "KO": {"sector": "Consumer Staples", "themes": [], "category": CATEGORY_CONSUMER_STAPLES},
    "VZ": {"sector": "Communication Services", "themes": [], "category": CATEGORY_COMM_SERVICES},
    "T": {"sector": "Communication Services", "themes": [], "category": CATEGORY_COMM_SERVICES},
    "NEE": {"sector": "Utilities", "themes": [], "category": CATEGORY_UTILITIES},
    "DUK": {"sector": "Utilities", "themes": [], "category": CATEGORY_UTILITIES},
    "AMT": {"sector": "Real Estate", "themes": [], "category": CATEGORY_REAL_ESTATE},
    "PLD": {"sector": "Real Estate", "themes": [], "category": CATEGORY_REAL_ESTATE},
    "COIN": {"sector": "Financials", "themes": ["High-Beta / Momentum"], "category": CATEGORY_HIGH_BETA},
    "MARA": {"sector": "Financials", "themes": ["High-Beta / Momentum"], "category": CATEGORY_HIGH_BETA},
    "PYPL": {"sector": "Financials", "themes": ["Beaten-Down / Discount Zone"], "category": CATEGORY_BEATEN_DOWN},
    "DIS": {"sector": "Communication Services", "themes": ["Beaten-Down / Discount Zone"], "category": CATEGORY_BEATEN_DOWN},
    "BA": {"sector": "Industrials", "themes": ["Beaten-Down / Discount Zone"], "category": CATEGORY_BEATEN_DOWN},
    "SPY": {"sector": "Broad Market", "themes": ["Market Context"], "category": CATEGORY_ETFS_LEVERAGED},
    "QQQ": {"sector": "Broad Market", "themes": ["Market Context"], "category": CATEGORY_ETFS_LEVERAGED},
    "TQQQ": {"sector": "Technology", "themes": ["ETFs & Leveraged ETFs", "High-Beta / Momentum"], "category": CATEGORY_ETFS_LEVERAGED},
    "SQQQ": {"sector": "Technology", "themes": ["ETFs & Leveraged ETFs", "High-Beta / Momentum"], "category": CATEGORY_ETFS_LEVERAGED},
}

UNIVERSE_TICKERS: Dict[str, List[str]] = {
    "soxl_focus": soxl_focused_tickers(include_extended=False),
    "ai_semiconductors": ["NVDA", "AMD", "AVGO", "TSM", "QCOM", "MU", "ASML", "INTC", "SMH", "SOXX"],
    "mega_cap_tech": ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "NFLX"],
    "healthcare": ["UNH", "JNJ", "PFE", "LLY"],
    "financials": ["JPM", "BAC", "GS"],
    "energy": ["XOM", "CVX"],
    "materials": ["FCX", "NEM"],
    "industrials": ["CAT", "DE"],
    "consumer_discretionary": ["TSLA", "HD", "AMZN"],
    "consumer_staples": ["PG", "KO"],
    "communication_services": ["GOOGL", "META", "NFLX", "VZ", "T"],
    "utilities": ["NEE", "DUK"],
    "real_estate": ["AMT", "PLD"],
    "etfs_leveraged": list(SCAN_GROUP_PRIMARY_LEVERAGED) + ["SMH", "SOXX", "TQQQ", "SQQQ", "SPY", "QQQ"],
    "high_beta_momentum": ["PLTR", "TSLA", "COIN", "MARA", "TQQQ", "SQQQ"],
    "beaten_down_discount": ["INTC", "PYPL", "DIS", "BA"],
    "custom": [],
    "pltr_drivers": ["ORCL", "MSFT", "AMZN", "ACN", "BAH", "LDOS", "SAIC", "LMT", "HCA"],
}


def _dedupe_upper(tickers: List[str]) -> List[str]:
    seen = set()
    out = []
    for t in tickers:
        u = t.upper().strip()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def build_default_opportunity_tickers() -> List[str]:
    """Broad default scan universe — multi-sector, SOXL is one ETF among many."""
    tickers: List[str] = []
    for key in DEFAULT_OPPORTUNITY_UNIVERSE_KEYS:
        tickers.extend(UNIVERSE_TICKERS[key])
    return _dedupe_upper(tickers)


# Populated after UNIVERSE_TICKERS is defined
UNIVERSE_TICKERS["opportunity_scan"] = build_default_opportunity_tickers()


@dataclass(frozen=True)
class OpportunityUniverse:
    key: str
    label: str
    tickers: Tuple[str, ...]
    default_category: str
    groups: Tuple[Dict, ...] = ()
    purpose: str = ""
    universe_theme_tags: Tuple[str, ...] = ()


def get_pltr_driver_themes_for_ticker(ticker: str) -> List[str]:
    """Theme tags for a ticker within the PLTR driver universe."""
    return list(PLTR_DRIVER_TICKER_THEMES.get(ticker.upper(), []))


def get_opportunity_universe(name: str, *, custom_tickers: Optional[List[str]] = None) -> OpportunityUniverse:
    key = name.lower().strip()
    if key not in OPPORTUNITY_UNIVERSE_KEYS:
        choices = ", ".join(OPPORTUNITY_UNIVERSE_KEYS)
        raise ValueError(f"Unknown opportunity universe: {name}. Choose: {choices}")

    if key == "custom":
        tickers = _dedupe_upper(custom_tickers or [])
        if not tickers:
            raise ValueError("Custom universe requires --tickers TICKER [TICKER ...]")
    else:
        tickers = list(UNIVERSE_TICKERS[key])

    default_category = _default_category_for_universe(key)
    groups: Tuple[Dict, ...] = ()
    purpose = ""
    universe_theme_tags: Tuple[str, ...] = ()
    if key == "pltr_drivers":
        groups = PLTR_DRIVER_GROUPS
        purpose = PLTR_DRIVER_PURPOSE
        universe_theme_tags = PLTR_DRIVER_THEME_TAGS

    return OpportunityUniverse(
        key=key,
        label=UNIVERSE_LABELS[key],
        tickers=tuple(tickers),
        default_category=default_category,
        groups=groups,
        purpose=purpose,
        universe_theme_tags=universe_theme_tags,
    )


def all_opportunity_universes(*, exclude_custom: bool = True) -> List[OpportunityUniverse]:
    keys = [k for k in OPPORTUNITY_UNIVERSE_KEYS if not (exclude_custom and k == "custom")]
    return [get_opportunity_universe(k) for k in keys]


def get_ticker_profile(ticker: str) -> Dict:
    t = ticker.upper()
    if t in TICKER_PROFILES:
        return dict(TICKER_PROFILES[t])
    return {"sector": "Unknown", "themes": [], "category": CATEGORY_CUSTOM}


def _default_category_for_universe(key: str) -> str:
    mapping = {
        "soxl_focus": CATEGORY_AI_SEMIS,
        "ai_semiconductors": CATEGORY_AI_SEMIS,
        "mega_cap_tech": CATEGORY_MEGA_CAP_TECH,
        "healthcare": CATEGORY_HEALTHCARE,
        "financials": CATEGORY_FINANCIALS,
        "energy": CATEGORY_ENERGY,
        "materials": CATEGORY_MATERIALS,
        "industrials": CATEGORY_INDUSTRIALS,
        "consumer_discretionary": CATEGORY_CONSUMER_DISC,
        "consumer_staples": CATEGORY_CONSUMER_STAPLES,
        "communication_services": CATEGORY_COMM_SERVICES,
        "utilities": CATEGORY_UTILITIES,
        "real_estate": CATEGORY_REAL_ESTATE,
        "etfs_leveraged": CATEGORY_ETFS_LEVERAGED,
        "high_beta_momentum": CATEGORY_HIGH_BETA,
        "beaten_down_discount": CATEGORY_BEATEN_DOWN,
        "custom": CATEGORY_CUSTOM,
        "opportunity_scan": CATEGORY_TRADE_READY,
        "pltr_drivers": CATEGORY_PLTR_DRIVERS,
    }
    return mapping.get(key, CATEGORY_CUSTOM)
