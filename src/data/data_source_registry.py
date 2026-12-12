"""
Central data source registry — provenance, priority, and capability metadata.
Research-only. Never prints API secrets.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


DATA_TYPES = (
    "live_quote",
    "historical_ohlcv",
    "options_chain",
    "fundamentals",
    "financial_statements",
    "filings",
    "transcripts",
    "earnings_dates",
    "news",
    "macro",
    "etf_holdings",
    "manual_notes",
    "validation_outputs",
)


@dataclass
class DataSourceSpec:
    source_name: str
    source_type: str
    data_types_supported: List[str]
    priority: int
    reliability_label: str
    free_or_paid: str
    latency_profile: str
    api_key_required: bool
    point_in_time_safe: bool
    backtest_safe: bool
    fallback_allowed: bool
    known_limitations: List[str] = field(default_factory=list)
    failure_modes: List[str] = field(default_factory=list)
    recommended_use: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def build_source_registry() -> List[DataSourceSpec]:
    return [
        DataSourceSpec(
            source_name="polygon_massive",
            source_type="market_data_api",
            data_types_supported=["live_quote", "historical_ohlcv"],
            priority=1,
            reliability_label="high",
            free_or_paid="paid_tier",
            latency_profile="low",
            api_key_required=True,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=True,
            known_limitations=["Rate limits on free tier", "Auth disables after 401/403"],
            failure_modes=["rate_limit", "auth_failure", "empty_response"],
            recommended_use="Primary OHLCV/quote when MASSIVE_API_KEY or POLYGON_API_KEY set",
        ),
        DataSourceSpec(
            source_name="yahoo_finance",
            source_type="market_data_api",
            data_types_supported=["live_quote", "historical_ohlcv", "fundamentals"],
            priority=2,
            reliability_label="medium",
            free_or_paid="free",
            latency_profile="medium",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=True,
            known_limitations=["Intermittent empty responses", "Adjusted close basis required"],
            failure_modes=["empty_ohlcv", "timeout", "delisted_symbol"],
            recommended_use="Secondary OHLCV and quote; fundamentals via yfinance.info",
        ),
        DataSourceSpec(
            source_name="local_ohlcv_cache",
            source_type="local_cache",
            data_types_supported=["historical_ohlcv"],
            priority=3,
            reliability_label="high_when_fresh",
            free_or_paid="free",
            latency_profile="instant",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=True,
            known_limitations=["Stale after 7 days without refresh", "Snapshot of prior fetch"],
            failure_modes=["missing_file", "stale_cache"],
            recommended_use="Reproducible backtests; refresh via cache-ohlcv",
        ),
        DataSourceSpec(
            source_name="alpha_vantage",
            source_type="fundamentals_api",
            data_types_supported=["fundamentals", "financial_statements"],
            priority=2,
            reliability_label="medium",
            free_or_paid="freemium",
            latency_profile="slow",
            api_key_required=True,
            point_in_time_safe=False,
            backtest_safe=False,
            fallback_allowed=True,
            known_limitations=["Rate limits", "Not point-in-time for backtests"],
            failure_modes=["rate_limit", "missing_key"],
            recommended_use="Fill gaps when Yahoo fundamentals incomplete",
        ),
        DataSourceSpec(
            source_name="finnhub",
            source_type="news_earnings_api",
            data_types_supported=["news", "earnings_dates"],
            priority=2,
            reliability_label="medium",
            free_or_paid="freemium",
            latency_profile="medium",
            api_key_required=True,
            point_in_time_safe=False,
            backtest_safe=False,
            fallback_allowed=True,
            known_limitations=["Headline coverage varies by ticker"],
            failure_modes=["rate_limit", "timeout"],
            recommended_use="News sentiment and earnings calendar",
        ),
        DataSourceSpec(
            source_name="newsapi",
            source_type="news_api",
            data_types_supported=["news"],
            priority=3,
            reliability_label="medium",
            free_or_paid="freemium",
            latency_profile="medium",
            api_key_required=True,
            point_in_time_safe=False,
            backtest_safe=False,
            fallback_allowed=True,
            known_limitations=["Delayed headlines on free tier"],
            failure_modes=["timeout", "missing_key"],
            recommended_use="Secondary news headlines for sentiment",
        ),
        DataSourceSpec(
            source_name="sec_edgar",
            source_type="regulatory_filings",
            data_types_supported=["filings", "financial_statements"],
            priority=1,
            reliability_label="high",
            free_or_paid="free",
            latency_profile="slow",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=False,
            known_limitations=[
                "Requires CIK mapping (ETFs often missing)",
                "8-K excerpt is heuristic, not full transcript",
            ],
            failure_modes=["cik_missing", "network_unavailable"],
            recommended_use="High-trust reported fundamentals when available",
        ),
        DataSourceSpec(
            source_name="fred_alfred",
            source_type="macro_series",
            data_types_supported=["macro"],
            priority=2,
            reliability_label="high",
            free_or_paid="free",
            latency_profile="slow",
            api_key_required=False,
            point_in_time_safe=False,
            backtest_safe=False,
            fallback_allowed=True,
            known_limitations=["Revised series can cause lookahead if vintage ignored"],
            failure_modes=["series_missing", "network_unavailable"],
            recommended_use="Macro regime context with vintage awareness",
        ),
        DataSourceSpec(
            source_name="catalyst_research_engine",
            source_type="automated_research",
            data_types_supported=["filings", "earnings_dates", "news", "manual_notes"],
            priority=1,
            reliability_label="high_when_merged",
            free_or_paid="free",
            latency_profile="medium",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=True,
            known_limitations=[
                "SEC 8-K excerpt is heuristic",
                "Finnhub news/EPS require API key for full coverage",
            ],
            failure_modes=["cik_missing", "rate_limit", "partial_sources"],
            recommended_use="Primary catalyst/document intelligence — SEC + Finnhub + news merge",
        ),
        DataSourceSpec(
            source_name="manual_quartr_notes",
            source_type="manual_research",
            data_types_supported=["manual_notes", "transcripts"],
            priority=1,
            reliability_label="high_when_present",
            free_or_paid="free",
            latency_profile="instant",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=False,
            known_limitations=["Optional override — coverage depends on manual import"],
            failure_modes=["not_imported"],
            recommended_use="Optional high-confidence override — import-quartr-notes CSV",
        ),
        DataSourceSpec(
            source_name="manual_tradingview_notes",
            source_type="manual_research",
            data_types_supported=["manual_notes"],
            priority=2,
            reliability_label="medium",
            free_or_paid="free",
            latency_profile="instant",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=False,
            known_limitations=["No TradingView scraping — manual only"],
            failure_modes=["not_provided"],
            recommended_use="Document checklist via document-status",
        ),
        DataSourceSpec(
            source_name="local_research_board",
            source_type="local_output",
            data_types_supported=["validation_outputs"],
            priority=1,
            reliability_label="high",
            free_or_paid="free",
            latency_profile="instant",
            api_key_required=False,
            point_in_time_safe=True,
            backtest_safe=True,
            fallback_allowed=False,
            known_limitations=["Reflects scan-time data quality at export"],
            failure_modes=["missing_export"],
            recommended_use="Latest Research Board CSV/JSON exports",
        ),
        DataSourceSpec(
            source_name="notion_manual",
            source_type="manual_sync",
            data_types_supported=["manual_notes"],
            priority=3,
            reliability_label="medium",
            free_or_paid="paid",
            latency_profile="medium",
            api_key_required=True,
            point_in_time_safe=False,
            backtest_safe=False,
            fallback_allowed=False,
            known_limitations=["Manual sync only — not auto on scan"],
            failure_modes=["invalid_database_id", "auth_failure"],
            recommended_use="Push Research Board exports when explicitly synced",
        ),
    ]


def _api_key_status() -> Dict[str, str]:
    import os

    try:
        from src.config.settings import get_settings

        s = get_settings()

        def _st(val: str) -> str:
            v = (val or "").strip()
            if not v or v.lower().startswith("your_"):
                return "NOT_SET"
            return "SET"

        return {
            "MASSIVE_API_KEY": _st(os.getenv("MASSIVE_API_KEY", "")),
            "POLYGON_API_KEY": _st(os.getenv("POLYGON_API_KEY", "")),
            "FINNHUB_API_KEY": _st(s.finnhub_api_key),
            "NEWSAPI_KEY": _st(s.newsapi_key),
            "ALPHA_VANTAGE_API_KEY": _st(s.alpha_vantage_api_key),
            "NOTION_API_KEY": _st(s.notion_api_key),
        }
    except Exception:
        return {k: "SET" if os.getenv(k) else "NOT_SET" for k in (
            "MASSIVE_API_KEY", "POLYGON_API_KEY", "FINNHUB_API_KEY",
            "NEWSAPI_KEY", "ALPHA_VANTAGE_API_KEY", "NOTION_API_KEY",
        )}


def build_data_sources_report() -> Dict[str, Any]:
    import os

    keys = _api_key_status()
    sources = [s.to_dict() for s in build_source_registry()]
    return {
        "sources": sources,
        "api_key_status": keys,
        "disclaimer": "Research-only — API keys shown as SET/NOT_SET only.",
    }


def format_data_sources_console(report: Dict[str, Any]) -> str:
    lines = ["", "DATA SOURCE REGISTRY", "=" * 60]
    for src in report.get("sources") or []:
        lines.append(
            f"  · {src['source_name']} [{src['reliability_label']}] "
            f"priority={src['priority']} types={','.join(src['data_types_supported'][:3])}..."
        )
        lines.append(f"    Use: {src.get('recommended_use', '')[:70]}")
    lines.append("\nAPI KEY STATUS (not values):")
    for k, v in (report.get("api_key_status") or {}).items():
        lines.append(f"  · {k}: {v}")
    return "\n".join(lines)
