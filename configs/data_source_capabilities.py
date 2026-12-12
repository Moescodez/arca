"""
DATAFILL1 — Real source capability matrix with implementation detection.

Research-only. Does not assume a source is live — checks env keys and code paths.
"""

from __future__ import annotations

import importlib.util
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from configs.source_registry import build_source_registry_entries


@dataclass
class SourceCapability:
    source_name: str
    category: str
    fields_provided: List[str]
    requires_api_key: bool
    env_key: str
    endpoint_client_module: str
    realtime_level: str  # real_time / delayed / daily / cached / manual
    stale_after_minutes: Optional[int] = None
    stale_after_days: Optional[int] = None
    confidence_rank: int = 3
    cost_or_rate_limit_note: str = ""
    fallback_sources: List[str] = field(default_factory=list)
    failure_modes: List[str] = field(default_factory=list)
    terms_note: str = "Use per provider ToS; research-only."
    implemented: bool = False
    health_status: str = "NOT_CONFIGURED"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _module_exists(path: str) -> bool:
    return importlib.util.find_spec(path) is not None


def _detect_implemented(module_path: str) -> bool:
    return _module_exists(module_path)


def build_source_capability_matrix() -> List[SourceCapability]:
    """Build capability matrix from registry + code detection."""
    registry = {e.source_name: e for e in build_source_registry_entries()}
    caps: List[SourceCapability] = []

    definitions = [
        ("Yahoo Finance", "price_ohlcv", "src.data_fetchers.yahoo_fetcher", ["current_price", "ohlcv_history", "open", "high", "low", "close", "volume"], "delayed", 1440, 1),
        ("Polygon", "price_ohlcv", "src.data_fetchers.polygon_fetcher", ["current_price", "ohlcv_history", "intraday_bars"], "real_time", 15, 1),
        ("Alpha Vantage", "fundamentals", "src.data_fetchers.alpha_vantage_fetcher", ["revenue", "eps", "margins", "valuation_ratios", "market_cap"], "daily", None, 7),
        ("Finnhub", "earnings", "src.data_fetchers.finnhub_fetcher", ["earnings_calendar", "latest_news", "company_events"], "delayed", 60, 1),
        ("NewsAPI", "news", "src.data_fetchers.news_fetcher", ["latest_news", "macro_sector_catalyst"], "delayed", 60, 1),
        ("SEC EDGAR", "sec_edgar", "src.data_fetchers.sec_edgar_fetcher", ["latest_10k", "latest_10q", "latest_8k", "sec_filing_summaries"], "daily", None, 30),
        ("local OHLCV cache", "price_ohlcv", "src.data_fetchers.ohlcv_cache", ["ohlcv_history", "ema_20", "ema_50", "ema_200", "rsi", "atr"], "cached", None, 7),
        ("local pattern accuracy", "patterns", "src.backtest.pattern_backtester", ["historical_win_rate", "sample_size", "pattern_dependability_label"], "cached", None, 30),
        ("manual Quartr notes", "manual_notes", "src.strategy.quartr_research", ["guidance_catalyst_notes"], "manual", None, 90),
        ("Yahoo Finance", "options", "src.data.multi_source_fetcher", ["options_chain", "expiration_date", "dte"], "delayed", 60, 1),
        ("Polygon", "options", "src.data_fetchers.polygon_fetcher", ["options_chain", "bid_ask_spread", "open_interest"], "real_time", 15, 1),
        ("Yahoo Finance", "market_regime", "src.data.multi_source_fetcher", ["SPY", "QQQ", "VIX", "sector_etf_context"], "delayed", 1440, 1),
    ]

    for name, category, module, fields, rt_level, stale_min, stale_days in definitions:
        reg = registry.get(name)
        env_key = reg.env_key_name if reg else ""
        requires_key = reg.requires_api_key if reg else False
        health = reg.enabled_status if reg else "NOT_CONFIGURED"
        implemented = _detect_implemented(module)
        if name == "SEC EDGAR" and health == "KEY_MISSING":
            health = "KEY_MISSING"
        caps.append(
            SourceCapability(
                source_name=name,
                category=category,
                fields_provided=fields,
                requires_api_key=requires_key,
                env_key=env_key,
                endpoint_client_module=module,
                realtime_level=rt_level,
                stale_after_minutes=stale_min,
                stale_after_days=stale_days,
                confidence_rank=reg.confidence_rank if reg else 3,
                cost_or_rate_limit_note=(reg.limitations[0] if reg and reg.limitations else ""),
                fallback_sources=[reg.fallback_use] if reg and reg.fallback_use else [],
                failure_modes=(reg.limitations if reg else []),
                implemented=implemented,
                health_status=health,
            )
        )
    return caps


def capability_summary() -> Dict[str, Any]:
    caps = build_source_capability_matrix()
    by_category: Dict[str, List[str]] = {}
    for c in caps:
        by_category.setdefault(c.category, []).append(c.source_name)
    return {
        "total_sources": len(caps),
        "implemented_count": sum(1 for c in caps if c.implemented),
        "configured_count": sum(1 for c in caps if c.health_status in ("AVAILABLE", "ENABLED")),
        "by_category": by_category,
        "capabilities": [c.to_dict() for c in caps],
    }
