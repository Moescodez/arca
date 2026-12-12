"""
DATAEDGE1 — Source registry with field coverage and confidence metadata.
Research-only. Never prints API secrets.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

SOURCE_CATEGORIES = (
    "price_ohlcv",
    "fundamentals",
    "news",
    "earnings",
    "options",
    "technical",
    "patterns",
    "backtest",
    "market_regime",
    "manual_notes",
)


@dataclass
class SourceRegistryEntry:
    source_name: str
    source_type: str  # api / local_cache / report / manual
    category: str
    fields_provided: List[str]
    realtime_level: str  # realtime / delayed / daily / cached / manual
    requires_api_key: bool
    env_key_name: str
    confidence_rank: int
    stale_after_days: int
    preferred_use: str
    fallback_use: str
    limitations: List[str] = field(default_factory=list)
    enabled_status: str = "NOT_CONFIGURED"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _key_status(env_name: str) -> str:
    if not env_name:
        return "AVAILABLE"
    val = os.getenv(env_name, "").strip()
    return "AVAILABLE" if val else "KEY_MISSING"


def build_source_registry_entries() -> List[SourceRegistryEntry]:
    """Return all supported sources with current enabled status."""
    entries = [
        SourceRegistryEntry(
            source_name="Yahoo Finance",
            source_type="api",
            category="price_ohlcv",
            fields_provided=["current_price", "ohlcv_history", "fundamentals", "options_chain"],
            realtime_level="delayed",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=2,
            stale_after_days=1,
            preferred_use="Secondary OHLCV/quote; primary fundamentals via yfinance",
            fallback_use="When Polygon unavailable",
            limitations=["Intermittent empty responses", "Adjusted close basis"],
            enabled_status="AVAILABLE",
        ),
        SourceRegistryEntry(
            source_name="Finnhub",
            source_type="api",
            category="earnings",
            fields_provided=["earnings_calendar", "latest_news", "company_events"],
            realtime_level="delayed",
            requires_api_key=True,
            env_key_name="FINNHUB_API_KEY",
            confidence_rank=2,
            stale_after_days=1,
            preferred_use="Earnings calendar and company news",
            fallback_use="NewsAPI for headlines",
            limitations=["Rate limits on free tier"],
            enabled_status=_key_status("FINNHUB_API_KEY"),
        ),
        SourceRegistryEntry(
            source_name="Polygon",
            source_type="api",
            category="price_ohlcv",
            fields_provided=["current_price", "ohlcv_history", "options_chain"],
            realtime_level="realtime",
            requires_api_key=True,
            env_key_name="POLYGON_API_KEY",
            confidence_rank=1,
            stale_after_days=1,
            preferred_use="Primary quote/OHLCV when key present",
            fallback_use="Yahoo Finance",
            limitations=["Free tier rate limits"],
            enabled_status=_key_status("POLYGON_API_KEY") if _key_status("POLYGON_API_KEY") != "KEY_MISSING" else _key_status("MASSIVE_API_KEY"),
        ),
        SourceRegistryEntry(
            source_name="Alpha Vantage",
            source_type="api",
            category="fundamentals",
            fields_provided=["revenue", "revenue_growth", "eps", "margins", "valuation_ratios"],
            realtime_level="daily",
            requires_api_key=True,
            env_key_name="ALPHA_VANTAGE_API_KEY",
            confidence_rank=2,
            stale_after_days=7,
            preferred_use="Fundamentals corroboration",
            fallback_use="Yahoo Finance",
            limitations=["Rate limits", "Not point-in-time safe"],
            enabled_status=_key_status("ALPHA_VANTAGE_API_KEY"),
        ),
        SourceRegistryEntry(
            source_name="NewsAPI",
            source_type="api",
            category="news",
            fields_provided=["latest_news", "macro_sector_catalyst"],
            realtime_level="delayed",
            requires_api_key=True,
            env_key_name="NEWS_API_KEY",
            confidence_rank=3,
            stale_after_days=1,
            preferred_use="Headline catalyst context",
            fallback_use="Finnhub company news",
            limitations=["100 requests/day free tier"],
            enabled_status=_key_status("NEWS_API_KEY"),
        ),
        SourceRegistryEntry(
            source_name="SEC EDGAR",
            source_type="api",
            category="fundamentals",
            fields_provided=["sec_filing_summaries", "cash", "debt", "risk_flags", "business_description"],
            realtime_level="daily",
            requires_api_key=False,
            env_key_name="SEC_EDGAR_USER_AGENT",
            confidence_rank=1,
            stale_after_days=30,
            preferred_use="Official filing context",
            fallback_use="Yahoo/Alpha Vantage fundamentals",
            limitations=["Requires SEC_EDGAR_USER_AGENT", "Parsing not always automated"],
            enabled_status="AVAILABLE" if os.getenv("SEC_EDGAR_USER_AGENT", "").strip() else "KEY_MISSING",
        ),
        SourceRegistryEntry(
            source_name="local OHLCV cache",
            source_type="local_cache",
            category="price_ohlcv",
            fields_provided=["ohlcv_history", "ema_20", "ema_50", "ema_200", "rsi", "atr", "volume_trend"],
            realtime_level="cached",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=1,
            stale_after_days=7,
            preferred_use="Reproducible technical analysis",
            fallback_use="Live Yahoo/Polygon fetch",
            limitations=["Stale after 7 days without refresh"],
            enabled_status="AVAILABLE",
        ),
        SourceRegistryEntry(
            source_name="local report cache",
            source_type="report",
            category="backtest",
            fields_provided=["research_board", "backtest_summary", "validation_outputs"],
            realtime_level="cached",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=1,
            stale_after_days=14,
            preferred_use="Latest scan exports",
            fallback_use="Re-run scan",
            limitations=["Snapshot of last export"],
            enabled_status="AVAILABLE",
        ),
        SourceRegistryEntry(
            source_name="pattern_accuracy reports",
            source_type="report",
            category="patterns",
            fields_provided=["historical_win_rate", "historical_sample_size", "false_breakout_rate", "pattern_dependability_label"],
            realtime_level="cached",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=1,
            stale_after_days=30,
            preferred_use="Pattern dependability context",
            fallback_use="Run pattern-accuracy backtest",
            limitations=["Requires prior backtest run"],
            enabled_status="AVAILABLE",
        ),
        SourceRegistryEntry(
            source_name="local backtest reports",
            source_type="report",
            category="backtest",
            fields_provided=["avg_forward_return", "avg_realized_rr", "backtest_edge_label"],
            realtime_level="cached",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=1,
            stale_after_days=30,
            preferred_use="Validation lab outputs",
            fallback_use="Run backtest-research-board",
            limitations=["Historical snapshot only"],
            enabled_status="AVAILABLE",
        ),
        SourceRegistryEntry(
            source_name="manual Quartr notes",
            source_type="manual",
            category="manual_notes",
            fields_provided=["guidance_catalyst_notes", "manual_quartr_notes"],
            realtime_level="manual",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=4,
            stale_after_days=90,
            preferred_use="High-confidence manual catalyst override",
            fallback_use="SEC/Finnhub catalyst research",
            limitations=["Manual import only — labeled manual"],
            enabled_status="MANUAL_ONLY",
        ),
        SourceRegistryEntry(
            source_name="manual TradingView notes",
            source_type="manual",
            category="manual_notes",
            fields_provided=["manual_contract_checklist", "chart_notes"],
            realtime_level="manual",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=4,
            stale_after_days=90,
            preferred_use="Chart-level manual review",
            fallback_use="Local technical desk",
            limitations=["Manual notes only — no scraping"],
            enabled_status="MANUAL_ONLY",
        ),
        SourceRegistryEntry(
            source_name="manual Notion notes",
            source_type="manual",
            category="manual_notes",
            fields_provided=["manual_notion_notes", "research_memo"],
            realtime_level="manual",
            requires_api_key=False,
            env_key_name="",
            confidence_rank=4,
            stale_after_days=90,
            preferred_use="Research memo and review tracking",
            fallback_use="Local evidence report",
            limitations=["Manual sync only"],
            enabled_status="MANUAL_ONLY",
        ),
    ]
    return entries


def registry_by_name(name: str) -> Optional[SourceRegistryEntry]:
    key = name.lower().replace(" ", "_")
    for entry in build_source_registry_entries():
        if entry.source_name.lower().replace(" ", "_") == key:
            return entry
        if key in entry.source_name.lower().replace(" ", "_"):
            return entry
    return None


def sources_for_category(category: str) -> List[SourceRegistryEntry]:
    return [e for e in build_source_registry_entries() if e.category == category]


def registry_with_capabilities() -> Dict[str, Any]:
    """DATAFILL1 — combine registry entries with capability matrix."""
    from configs.data_source_capabilities import capability_summary

    return {
        "entries": [e.to_dict() for e in build_source_registry_entries()],
        "capabilities": capability_summary(),
    }
