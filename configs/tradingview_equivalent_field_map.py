"""
TV-MIRROR1 — TradingView-visible categories mapped to canonical fields and allowed machine sources.

TradingView defines the schema; official providers supply machine-readable data.
No TradingView page scraping or bulk paid-data extraction.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

TV_PULL_STATUSES = (
    "official_external_source_available",
    "display_only_not_pulled",
    "webhook_only",
    "unavailable_without_license",
)

MISSING_BEHAVIORS = ("mark_missing", "optional", "manual_review_required", "block_hc")


@dataclass(frozen=True)
class TVEquivalentField:
    tradingview_category: str
    tradingview_visible_name: str
    canonical_field_name: str
    data_type: str
    preferred_machine_source: str
    backup_machine_sources: Tuple[str, ...] = ()
    source_priority: int = 1
    allowed_to_cache: bool = True
    required_for_fundamentals_grade: bool = False
    required_for_technical_grade: bool = False
    required_for_high_conviction: bool = False
    stale_after: str = "24h"
    missing_behavior: str = "mark_missing"
    notes: str = ""
    tradingview_direct_pull_status: str = "display_only_not_pulled"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _fields(category: str, rows: List[Dict[str, Any]]) -> List[TVEquivalentField]:
    out: List[TVEquivalentField] = []
    for row in rows:
        out.append(
            TVEquivalentField(
                tradingview_category=category,
                tradingview_visible_name=row["visible"],
                canonical_field_name=row["canonical"],
                data_type=row.get("type", "float"),
                preferred_machine_source=row["preferred"],
                backup_machine_sources=tuple(row.get("backups", ())),
                source_priority=row.get("priority", 1),
                allowed_to_cache=row.get("cache", True),
                required_for_fundamentals_grade=row.get("fund_grade", False),
                required_for_technical_grade=row.get("tech_grade", False),
                required_for_high_conviction=row.get("hc", False),
                stale_after=row.get("stale", "24h"),
                missing_behavior=row.get("missing", "mark_missing"),
                notes=row.get("notes", ""),
                tradingview_direct_pull_status=row.get("tv_status", "display_only_not_pulled"),
            )
        )
    return out


def build_tradingview_equivalent_field_map() -> List[TVEquivalentField]:
    """All TradingView-style fields mapped to allowed machine-readable sources."""
    fields: List[TVEquivalentField] = []

    fields += _fields(
        "Stock Screener / Overview",
        [
            {"visible": "Symbol", "canonical": "ticker", "preferred": "local_universe", "type": "string", "fund_grade": True},
            {"visible": "Company name", "canonical": "company_name", "preferred": "yahoo_finance", "backups": ["finnhub", "sec_edgar"]},
            {"visible": "Exchange", "canonical": "exchange", "preferred": "yahoo_finance", "backups": ["finnhub"]},
            {"visible": "Sector", "canonical": "sector", "preferred": "yahoo_finance", "backups": ["alpha_vantage", "finnhub"], "fund_grade": True},
            {"visible": "Industry", "canonical": "industry", "preferred": "yahoo_finance", "backups": ["alpha_vantage", "finnhub"]},
            {"visible": "Market cap", "canonical": "market_cap", "preferred": "yahoo_finance", "backups": ["alpha_vantage", "finnhub"], "fund_grade": True, "hc": True},
            {"visible": "Price", "canonical": "price", "preferred": "polygon", "backups": ["yahoo_finance", "alpha_vantage"], "tech_grade": True, "hc": True},
            {"visible": "Change %", "canonical": "change_pct", "preferred": "yahoo_finance", "backups": ["polygon"], "tech_grade": True},
            {"visible": "Volume", "canonical": "volume", "preferred": "yahoo_finance", "backups": ["polygon", "local_ohlcv_cache"], "tech_grade": True},
            {"visible": "Relative volume", "canonical": "relative_volume", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance"], "tech_grade": True},
            {"visible": "Beta", "canonical": "beta", "preferred": "yahoo_finance", "backups": ["alpha_vantage"]},
            {"visible": "Analyst rating", "canonical": "analyst_rating", "preferred": "yahoo_finance", "backups": ["finnhub"], "missing": "optional"},
            {"visible": "Dividend yield", "canonical": "dividend_yield", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "EPS diluted TTM", "canonical": "eps_diluted_ttm", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "EPS growth YoY", "canonical": "eps_diluted_growth_yoy", "preferred": "alpha_vantage", "backups": ["yahoo_finance"], "fund_grade": True},
            {"visible": "P/E ratio", "canonical": "pe_ratio", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
        ],
    )

    fields += _fields(
        "Valuation",
        [
            {"visible": "Trailing P/E", "canonical": "trailing_pe", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "Forward P/E", "canonical": "forward_pe", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "Price/Sales", "canonical": "price_to_sales", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "Price/Book", "canonical": "price_to_book", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "EV/Sales", "canonical": "ev_to_sales", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "EV/EBITDA", "canonical": "ev_to_ebitda", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "PEG ratio", "canonical": "peg_ratio", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "Enterprise value", "canonical": "enterprise_value", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Profitability",
        [
            {"visible": "Gross margin", "canonical": "gross_margin", "preferred": "alpha_vantage", "backups": ["yahoo_finance", "sec_edgar"], "fund_grade": True},
            {"visible": "Operating margin", "canonical": "operating_margin", "preferred": "alpha_vantage", "backups": ["yahoo_finance", "sec_edgar"], "fund_grade": True},
            {"visible": "Net margin", "canonical": "net_margin", "preferred": "alpha_vantage", "backups": ["yahoo_finance"], "fund_grade": True},
            {"visible": "Return on assets", "canonical": "return_on_assets", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "Return on equity", "canonical": "return_on_equity", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "FCF margin", "canonical": "free_cash_flow_margin", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Income Statement",
        [
            {"visible": "Total revenue", "canonical": "total_revenue", "preferred": "sec_edgar", "backups": ["alpha_vantage", "yahoo_finance"], "fund_grade": True, "hc": True},
            {"visible": "Revenue growth YoY", "canonical": "revenue_growth_yoy", "preferred": "alpha_vantage", "backups": ["yahoo_finance"], "fund_grade": True},
            {"visible": "Gross profit", "canonical": "gross_profit", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Operating income", "canonical": "operating_income", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "fund_grade": True},
            {"visible": "Net income", "canonical": "net_income", "preferred": "sec_edgar", "backups": ["yahoo_finance", "alpha_vantage"], "fund_grade": True},
            {"visible": "EPS basic", "canonical": "eps_basic", "preferred": "alpha_vantage", "backups": ["yahoo_finance"], "fund_grade": True},
            {"visible": "EPS diluted", "canonical": "eps_diluted", "preferred": "alpha_vantage", "backups": ["yahoo_finance"], "fund_grade": True, "hc": True},
            {"visible": "EBITDA", "canonical": "ebitda", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Balance Sheet",
        [
            {"visible": "Total assets", "canonical": "total_assets", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Total liabilities", "canonical": "total_liabilities", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Cash & equivalents", "canonical": "cash_and_equivalents", "preferred": "yahoo_finance", "backups": ["sec_edgar"], "fund_grade": True},
            {"visible": "Total debt", "canonical": "total_debt", "preferred": "yahoo_finance", "backups": ["sec_edgar"], "fund_grade": True},
            {"visible": "Shareholder equity", "canonical": "shareholder_equity", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Shares outstanding", "canonical": "shares_outstanding", "preferred": "yahoo_finance", "backups": ["sec_edgar"], "missing": "optional"},
            {"visible": "Debt/Equity", "canonical": "debt_to_equity", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "fund_grade": True},
            {"visible": "Current ratio", "canonical": "current_ratio", "preferred": "yahoo_finance", "backups": ["alpha_vantage"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Cash Flow",
        [
            {"visible": "Operating cash flow", "canonical": "operating_cash_flow", "preferred": "sec_edgar", "backups": ["yahoo_finance", "alpha_vantage"], "fund_grade": True},
            {"visible": "Investing cash flow", "canonical": "investing_cash_flow", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Financing cash flow", "canonical": "financing_cash_flow", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Capital expenditures", "canonical": "capital_expenditures", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
            {"visible": "Free cash flow", "canonical": "free_cash_flow", "preferred": "sec_edgar", "backups": ["yahoo_finance", "alpha_vantage"], "fund_grade": True, "hc": True},
            {"visible": "Stock-based compensation", "canonical": "stock_based_compensation", "preferred": "sec_edgar", "backups": ["yahoo_finance"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Earnings Calendar",
        [
            {"visible": "Next earnings date", "canonical": "next_earnings_date", "preferred": "alpha_vantage", "backups": ["finnhub", "yahoo_finance"], "fund_grade": True},
            {"visible": "Last earnings date", "canonical": "last_earnings_date", "preferred": "alpha_vantage", "backups": ["finnhub"], "fund_grade": True},
            {"visible": "Report time", "canonical": "report_time", "preferred": "alpha_vantage", "backups": ["finnhub"], "notes": "Use reportedDate not fiscal period end"},
            {"visible": "Fiscal quarter", "canonical": "fiscal_quarter", "preferred": "alpha_vantage", "backups": ["finnhub"]},
            {"visible": "Reported date", "canonical": "reported_date", "preferred": "alpha_vantage", "backups": ["finnhub"], "fund_grade": True},
            {"visible": "EPS estimate", "canonical": "eps_estimate", "preferred": "alpha_vantage", "backups": ["finnhub"]},
            {"visible": "EPS actual", "canonical": "eps_actual", "preferred": "alpha_vantage", "backups": ["finnhub"], "fund_grade": True},
            {"visible": "EPS surprise %", "canonical": "eps_surprise_pct", "preferred": "alpha_vantage", "backups": ["finnhub"]},
            {"visible": "Revenue estimate", "canonical": "revenue_estimate", "preferred": "finnhub", "backups": ["alpha_vantage"], "missing": "optional"},
            {"visible": "Revenue actual", "canonical": "revenue_actual", "preferred": "finnhub", "backups": ["alpha_vantage"], "missing": "optional"},
        ],
    )

    fields += _fields(
        "Analyst Ratings / Estimates",
        [
            {"visible": "Analyst consensus", "canonical": "analyst_rating_consensus", "preferred": "yahoo_finance", "backups": ["finnhub"], "missing": "optional", "notes": "Not a system target"},
            {"visible": "Average price target", "canonical": "average_price_target", "preferred": "yahoo_finance", "backups": ["finnhub"], "missing": "optional", "notes": "Analyst target only"},
            {"visible": "Forward EPS estimate", "canonical": "forward_eps_estimate", "preferred": "yahoo_finance", "backups": ["alpha_vantage", "finnhub"], "missing": "optional"},
            {"visible": "Forward revenue estimate", "canonical": "forward_revenue_estimate", "preferred": "finnhub", "backups": ["alpha_vantage"], "missing": "optional", "tv_status": "unavailable_without_license"},
        ],
    )

    fields += _fields(
        "Technicals",
        [
            {"visible": "Current price", "canonical": "current_price", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance", "polygon"], "tech_grade": True, "hc": True},
            {"visible": "20 EMA", "canonical": "ema_20", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance"], "tech_grade": True},
            {"visible": "50 EMA", "canonical": "ema_50", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance"], "tech_grade": True},
            {"visible": "200 EMA", "canonical": "ema_200", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance"], "tech_grade": True},
            {"visible": "RSI", "canonical": "rsi", "preferred": "local_ohlcv_cache", "backups": ["alpha_vantage"], "tech_grade": True},
            {"visible": "ATR", "canonical": "atr", "preferred": "local_ohlcv_cache", "backups": ["yahoo_finance"], "tech_grade": True},
            {"visible": "Support levels", "canonical": "support_levels", "preferred": "local_pattern_engine", "backups": ["local_ohlcv_cache"], "tech_grade": True},
            {"visible": "Resistance levels", "canonical": "resistance_levels", "preferred": "local_pattern_engine", "backups": ["local_ohlcv_cache"], "tech_grade": True},
            {"visible": "Risk/reward", "canonical": "risk_reward", "preferred": "local_pattern_engine", "backups": [], "tech_grade": True, "missing": "manual_review_required"},
        ],
    )

    fields += _fields(
        "Options",
        [
            {"visible": "Expiration", "canonical": "expiration", "preferred": "polygon", "backups": ["yahoo_finance"], "missing": "manual_review_required"},
            {"visible": "DTE", "canonical": "dte", "preferred": "polygon", "backups": ["yahoo_finance"], "missing": "manual_review_required"},
            {"visible": "Implied volatility", "canonical": "implied_volatility", "preferred": "polygon", "backups": ["yahoo_finance"], "missing": "manual_review_required"},
            {"visible": "Open interest", "canonical": "open_interest", "preferred": "polygon", "backups": ["yahoo_finance"], "missing": "manual_review_required"},
            {"visible": "Bid/ask spread %", "canonical": "bid_ask_spread_pct", "preferred": "polygon", "backups": ["yahoo_finance"], "missing": "manual_review_required"},
        ],
    )

    fields += _fields(
        "Market Movers / Heatmap",
        [
            {"visible": "Top gainers", "canonical": "top_gainers", "preferred": "local_universe_scan", "backups": ["polygon"], "tv_status": "display_only_not_pulled"},
            {"visible": "Top losers", "canonical": "top_losers", "preferred": "local_universe_scan", "backups": ["polygon"]},
            {"visible": "Unusual volume", "canonical": "unusual_volume", "preferred": "local_universe_scan", "backups": ["yahoo_finance"]},
            {"visible": "Sector leaders", "canonical": "sector_leaders", "preferred": "local_universe_scan", "backups": ["finnhub"]},
        ],
    )

    fields += _fields(
        "News / Calendar / Macro",
        [
            {"visible": "Company news", "canonical": "company_news", "preferred": "finnhub", "backups": ["newsapi", "alpha_vantage"]},
            {"visible": "Earnings calendar events", "canonical": "earnings_calendar_events", "preferred": "alpha_vantage", "backups": ["finnhub"]},
            {"visible": "SEC 8-K events", "canonical": "sec_8k_events", "preferred": "sec_edgar", "backups": []},
            {"visible": "Economic calendar", "canonical": "economic_calendar_events", "preferred": "finnhub", "backups": [], "missing": "optional", "tv_status": "unavailable_without_license"},
        ],
    )

    # TradingView alert/webhook lane — events only, not bulk financial tables
    fields.append(
        TVEquivalentField(
            tradingview_category="TradingView Alerts",
            tradingview_visible_name="Alert webhook payload",
            canonical_field_name="tradingview_alert_event",
            data_type="json",
            preferred_machine_source="tradingview_webhook",
            backup_machine_sources=(),
            allowed_to_cache=True,
            missing_behavior="optional",
            notes="Observation only — validate against engine OHLCV; no auto-promotion",
            tradingview_direct_pull_status="webhook_only",
        )
    )

    return fields


def fields_for_group(group_key: str) -> List[TVEquivalentField]:
    """Map router group keys to field map categories."""
    group_map = {
        "overview": ("Stock Screener / Overview",),
        "valuation": ("Valuation",),
        "profitability": ("Profitability",),
        "income_statement": ("Income Statement",),
        "balance_sheet": ("Balance Sheet",),
        "cash_flow": ("Cash Flow",),
        "earnings": ("Earnings Calendar",),
        "estimates": ("Analyst Ratings / Estimates",),
        "technicals": ("Technicals",),
        "options": ("Options",),
        "market_movers": ("Market Movers / Heatmap",),
        "news": ("News / Calendar / Macro",),
    }
    cats = group_map.get(group_key, ())
    all_fields = build_tradingview_equivalent_field_map()
    return [f for f in all_fields if f.tradingview_category in cats]


def canonical_names_for_group(group_key: str) -> List[str]:
    return [f.canonical_field_name for f in fields_for_group(group_key)]


def field_map_summary() -> Dict[str, Any]:
    fields = build_tradingview_equivalent_field_map()
    by_category: Dict[str, int] = {}
    tv_only = 0
    machine = 0
    for f in fields:
        by_category[f.tradingview_category] = by_category.get(f.tradingview_category, 0) + 1
        if f.tradingview_direct_pull_status == "display_only_not_pulled":
            tv_only += 1
        if f.tradingview_direct_pull_status == "official_external_source_available" or f.preferred_machine_source != "tradingview":
            machine += 1
    return {
        "total_fields": len(fields),
        "categories": by_category,
        "display_only_on_tradingview": tv_only,
        "machine_source_available": machine,
        "no_scraping_policy": True,
    }
