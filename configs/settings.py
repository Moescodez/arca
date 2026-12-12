"""
SOXL Ultimate Research & Decision Support — Configuration

This module retains ticker universes, timeframes, and risk parameters.
API keys and environment-variable handling live in ``src/config/settings.py``.
"""

import os

# Re-export centralised settings so legacy imports continue to work.
# The .env file is loaded automatically when src.config.settings is imported.
from src.config.settings import (  # noqa: F401
    ALPHA_VANTAGE_API_KEY,
    DISCORD_WEBHOOK_URL,
    FINNHUB_API_KEY,
    GEMINI_API_KEY,
    GOOGLE_API_KEY,
    MASSIVE_API_KEY,
    NEWS_API_KEY,
    NOTION_API_KEY,
    NOTION_RESEARCH_DATABASE_ID,
    OPENAI_API_KEY,
    POLYGON_API_KEY,
    SMTP_PASSWORD,
    SMTP_USERNAME,
    TELEGRAM_BOT_TOKEN,
    TV_PASSWORD,
    TV_USERNAME,
    get_settings,
    validate_config,
)

# ---------------------------------------------------------------------------
# Ticker universes
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# SOXL-focused scan universes (Phase 8)
# ---------------------------------------------------------------------------

SCAN_GROUP_PRIMARY_LEVERAGED = ["SOXL", "SOXS"]

SCAN_GROUP_SEMICONDUCTOR_LEADERS = [
    "NVDA", "AMD", "AVGO", "TSM", "QCOM", "MU", "ASML", "SMH", "SOXX",
]

SCAN_GROUP_MARKET_CONTEXT = ["SPY", "QQQ"]

# Background research scheduler universe (Phase 2 — cloud automation)
SCHEDULER_TICKERS = ["QQQ", "SPY", "NVDA", "AAPL", "MSFT", "PLTR", "AMD"]

SCAN_GROUP_LABELS = {
    "primary_leveraged_etfs": "Primary Leveraged ETFs",
    "semiconductor_leaders": "Semiconductor Leaders",
    "market_context": "Market Context",
    "extended_holdings": "Extended SOXL Holdings",
}

# SOXL Holdings (semiconductor constituents — extended full scan)
SOXL_HOLDINGS = [
    "NVDA", "AVGO", "TSM", "AMD", "INTC",
    "QCOM", "MU", "LRCX", "KLAC", "AMAT",
    "MRVL", "NXPI", "ON", "MPWR", "RMBS",
    "SWKS", "TXN", "ADI", "MCHP", "ENTG",
]

# Top 10 for quick scan (legacy alias — prefer SOXL_QUICK_SCAN_TICKERS)
SOXL_TOP_10 = [
    "NVDA", "AVGO", "TSM", "AMD", "INTC",
    "QCOM", "MU", "LRCX", "KLAC", "AMAT",
]


def _dedupe_preserve_order(tickers: list) -> list:
    seen = set()
    out = []
    for t in tickers:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def soxl_focused_tickers(*, include_extended: bool = False) -> list:
    """Ordered SOXL research universe: ETFs → leaders → market context → optional extended."""
    core = _dedupe_preserve_order(
        SCAN_GROUP_PRIMARY_LEVERAGED
        + SCAN_GROUP_SEMICONDUCTOR_LEADERS
        + SCAN_GROUP_MARKET_CONTEXT
    )
    if not include_extended:
        return core
    extended = [t for t in SOXL_HOLDINGS if t not in core]
    return core + extended


SOXL_QUICK_SCAN_TICKERS = soxl_focused_tickers(include_extended=False)
SOXL_FULL_SCAN_TICKERS = soxl_focused_tickers(include_extended=True)


def get_scan_plan(mode: str = "full") -> list:
    """
    Return scan sections as (group_key, label, tickers).

    ``quick`` / ``verification`` modes scan the focused universe only.
    ``full`` adds extended SOXL holdings as a fourth group.
    """
    plan = [
        ("primary_leveraged_etfs", SCAN_GROUP_LABELS["primary_leveraged_etfs"], list(SCAN_GROUP_PRIMARY_LEVERAGED)),
        ("semiconductor_leaders", SCAN_GROUP_LABELS["semiconductor_leaders"], list(SCAN_GROUP_SEMICONDUCTOR_LEADERS)),
        ("market_context", SCAN_GROUP_LABELS["market_context"], list(SCAN_GROUP_MARKET_CONTEXT)),
    ]
    if mode == "full":
        core = set(soxl_focused_tickers(include_extended=False))
        extended = [t for t in SOXL_HOLDINGS if t not in core]
        if extended:
            plan.append(
                ("extended_holdings", SCAN_GROUP_LABELS["extended_holdings"], extended)
            )
    return plan


def ticker_scan_group(ticker: str) -> str:
    """Map a ticker to its scan group key."""
    if ticker in SCAN_GROUP_PRIMARY_LEVERAGED:
        return "primary_leveraged_etfs"
    if ticker in SCAN_GROUP_SEMICONDUCTOR_LEADERS:
        return "semiconductor_leaders"
    if ticker in SCAN_GROUP_MARKET_CONTEXT:
        return "market_context"
    if ticker in SOXL_HOLDINGS:
        return "extended_holdings"
    return "other"

# Index ETFs for day trading
INDEX_ETFS = {
    "SPY": "S&P 500",
    "QQQ": "Nasdaq 100",
    "IWM": "Russell 2000",
    "DIA": "Dow Jones",
}

# Big names for day trading / options
BIG_NAMES = {
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "GOOGL": "Alphabet",
    "AMZN": "Amazon",
    "META": "Meta",
    "TSLA": "Tesla",
    "NFLX": "Netflix",
    "AMD": "AMD",  # Already in SOXL
    "NVDA": "NVIDIA",  # Already in SOXL
}

# Swing trade candidates (3-6 month options)
SWING_CANDIDATES = [
    "NVDA", "AAPL", "MSFT", "GOOGL", "AMZN",
    "META", "TSLA", "AVGO", "TSM", "NFLX",
    "CRM", "ADBE", "PYPL", "UBER", "COIN",
]

# Macro indicators
MACRO_TICKERS = {
    "VIX": "^VIX",
    "DXY": "DX-Y.NYB",
    "TNX": "^TNX",
    "FVX": "^FVX",
    "COPPER": "HG=F",
    "GOLD": "GC=F",
    "SMH": "SMH",
    "SPY": "SPY",
    "QQQ": "QQQ",
}

# ThesisIQ command-center market movers (Yahoo symbols → friendly labels)
MARKET_MOVERS = {
    "SPY": "S&P 500",
    "QQQ": "Nasdaq-100",
    "IWM": "Russell 2000",
    "DIA": "Dow Jones",
    "BTC-USD": "Bitcoin",
    "^VIX": "VIX",
    "SMH": "Semiconductors",
    "GLD": "Gold",
}

# ---------------------------------------------------------------------------
# Timeframes
# ---------------------------------------------------------------------------
TIMEFRAMES = {
    "1M": {"period": "5y", "interval": "1mo"},
    "1W": {"period": "2y", "interval": "1wk"},
    "1D": {"period": "1y", "interval": "1d"},
    "1H": {"period": "1mo", "interval": "1h"},
    "30M": {"period": "1mo", "interval": "30m"},
    "15M": {"period": "5d", "interval": "15m"},
    "5M": {"period": "5d", "interval": "5m"},
    "1M_tf": {"period": "1d", "interval": "1m"},
}

# ---------------------------------------------------------------------------
# Grade thresholds
# ---------------------------------------------------------------------------
GRADE_THRESHOLDS = {
    "A+": 8.6, "A": 8.0, "B": 6.5, "C": 5.0, "D": 3.0,
}

# ---------------------------------------------------------------------------
# ETF / Index Watchlist (stocks & ETFs scanned like SOXL holdings)
# ---------------------------------------------------------------------------
ETF_WATCHLIST = {
    "SPY": "S&P 500 ETF",
    "QQQ": "Nasdaq-100 ETF",
    "IWM": "Russell 2000 ETF",
    "DIA": "Dow Jones ETF",
    "VIXY": "VIX Short-Term Futures ETF",
    "XLF": "Financials ETF",
    "XLE": "Energy ETF",
    "XLK": "Technology ETF",
    "XLU": "Utilities ETF",
    "SMH": "Semiconductor ETF",
}

# ---------------------------------------------------------------------------
# Tradovate Futures Universe
# Format: yahoo_symbol -> (tradovate_symbol, description)
# Yahoo symbols are used for data fetching; Tradovate symbols are what you trade
# ---------------------------------------------------------------------------
TRADOVATE_FUTURES = {
    # Equity Indices
    "ES=F": ("/ES", "E-mini S&P 500"),
    "NQ=F": ("/NQ", "E-mini Nasdaq-100"),
    "YM=F": ("/YM", "E-mini Dow"),
    "RTY=F": ("/RTY", "E-mini Russell 2000"),
    "MES=F": ("/MES", "Micro E-mini S&P 500"),
    "MNQ=F": ("/MNQ", "Micro E-mini Nasdaq-100"),
    # Interest Rates
    "ZN=F": ("/ZN", "10-Year T-Note"),
    "ZB=F": ("/ZB", "30-Year T-Bond"),
    "ZF=F": ("/ZF", "5-Year T-Note"),
    # Energies
    "CL=F": ("/CL", "Crude Oil"),
    "NG=F": ("/NG", "Natural Gas"),
    "RB=F": ("/RB", "RBOB Gasoline"),
    # Metals
    "GC=F": ("/GC", "Gold"),
    "SI=F": ("/SI", "Silver"),
    "HG=F": ("/HG", "Copper"),
    # FX (Tradovate does NOT trade FX spot; these are CFD proxies — omit or note)
    # "EURUSD=X": ("N/A", "Euro/USD — Not available on Tradovate"),
    # "GBPUSD=X": ("N/A", "GBP/USD — Not available on Tradovate"),
    # "JPYUSD=X": ("N/A", "JPY/USD — Not available on Tradovate"),
    # Agriculture
    "ZC=F": ("/ZC", "Corn"),
    "ZS=F": ("/ZS", "Soybeans"),
    "ZW=F": ("/ZW", "Wheat"),
    # Crypto
    "BTC=F": ("/BTC", "Bitcoin"),
    "ETH=F": ("/ETH", "Ethereum"),
}

# ---------------------------------------------------------------------------
# NinjaTrader Futures Universe
# Tradovate-compatible core plus NinjaTrader-specific FX, softs, and livestock.
# Format: yahoo_symbol -> (ninjatrader_symbol, description)
# ---------------------------------------------------------------------------
NINJATRADER_FUTURES = dict(TRADOVATE_FUTURES)
NINJATRADER_FUTURES.update({
    # FX
    "6E=F": ("/6E", "Euro FX Futures"),
    "6B=F": ("/6B", "British Pound Futures"),
    "6J=F": ("/6J", "Japanese Yen Futures"),
    "6A=F": ("/6A", "Australian Dollar Futures"),
    # Softs
    "KC=F": ("/KC", "Coffee"),
    "SB=F": ("/SB", "Sugar #11"),
    "CT=F": ("/CT", "Cotton #2"),
    # Livestock
    "LE=F": ("/LE", "Live Cattle"),
    "GF=F": ("/GF", "Feeder Cattle"),
    "HE=F": ("/HE", "Lean Hogs"),
})

# ---------------------------------------------------------------------------
# Risk parameters
# ---------------------------------------------------------------------------
MAX_POSITION_PCT = 0.20
STOP_LOSS_PCT = 0.08
TAKE_PROFIT_PCT = 0.20

# Paper account / decision-support sizing (Phase 10 — research only, no execution)
PAPER_ACCOUNT_SIZE = float(os.getenv("PAPER_ACCOUNT_SIZE", "1000"))
MAX_RISK_PER_TRADE_PCT = float(os.getenv("MAX_RISK_PER_TRADE_PCT", "1"))
MAX_POSITION_EXPOSURE_PCT = float(os.getenv("MAX_POSITION_EXPOSURE_PCT", "20"))
MIN_RR = float(os.getenv("MIN_RR", "1.5"))
