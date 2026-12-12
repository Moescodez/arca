"""
Phase H — Company evaluation framework (foundation behind the chart).

Research-only. Uses public Yahoo fundamentals when available; never guesses missing data.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from configs.company_evaluation import (
    COMPANY_EVAL_LABELS,
    COMPANY_OPPORTUNITY_ADJUST,
    COMPANY_WATCHLIST_BONUS,
    KNOWN_ETF_TICKERS,
    LABEL_SCORE_THRESHOLDS,
    SECTOR_QUALITY,
)
from configs.opportunity_universes import CATEGORY_ETFS_LEVERAGED

logger = logging.getLogger(__name__)

_fundamentals_cache: Dict[str, Dict[str, Any]] = {}


def clear_company_evaluation_cache() -> None:
    _fundamentals_cache.clear()
    try:
        from src.data_fetchers.alpha_vantage_fetcher import clear_alpha_vantage_cache

        clear_alpha_vantage_cache()
    except Exception:
        pass


def is_etf_instrument(ticker: str, record: Optional[Dict[str, Any]] = None) -> bool:
    symbol = ticker.upper().strip()
    if symbol in KNOWN_ETF_TICKERS:
        return True
    if record:
        group = record.get("scan_group") or ""
        if group in ("primary_leveraged_etfs", "market_context"):
            return True
        cat = record.get("category") or ""
        if CATEGORY_ETFS_LEVERAGED in str(cat) or "ETF" in str(cat).upper():
            return True
        themes = record.get("themes") or []
        if any("ETF" in str(t) for t in themes):
            return True
    return False


def fetch_alpha_vantage_fundamentals(ticker: str) -> Dict[str, Any]:
    """Alpha Vantage OVERVIEW — fills gaps when Yahoo fields are missing."""
    try:
        from src.data_fetchers.alpha_vantage_fetcher import AlphaVantageFetcher

        return AlphaVantageFetcher().fetch_overview(ticker)
    except Exception as exc:
        logger.debug("Alpha Vantage fetch failed for %s: %s", ticker, exc)
        return {"available": False, "source": "alpha_vantage"}


def merge_fundamentals(yahoo: Dict[str, Any], alpha: Dict[str, Any]) -> Dict[str, Any]:
    """Merge Yahoo + Alpha Vantage; prefer Yahoo when both present."""
    merged = dict(yahoo)
    if not alpha.get("available"):
        merged["fundamentals_sources"] = ["yahoo"] if yahoo.get("available") else []
        return merged

    sources = []
    if yahoo.get("available"):
        sources.append("yahoo")
    sources.append("alpha_vantage")

    for key, val in alpha.items():
        if key in ("ticker", "available", "source", "fundamentals_sources", "rate_limited"):
            continue
        if merged.get(key) is None and val is not None:
            merged[key] = val

    if not merged.get("available") and alpha.get("available"):
        merged["available"] = True

    merged["fundamentals_sources"] = sources
    return merged


def fetch_merged_fundamentals(ticker: str) -> Dict[str, Any]:
    """Yahoo first, Alpha Vantage fills missing fields."""
    symbol = ticker.upper().strip()
    if symbol in _fundamentals_cache:
        return _fundamentals_cache[symbol]

    yahoo_payload = _fetch_yahoo_uncached(symbol)
    alpha_payload = fetch_alpha_vantage_fundamentals(symbol)
    merged = merge_fundamentals(yahoo_payload, alpha_payload)
    _fundamentals_cache[symbol] = merged
    return merged


def _fetch_yahoo_uncached(symbol: str) -> Dict[str, Any]:
    """Yahoo fundamentals without using merge cache."""
    payload: Dict[str, Any] = {"ticker": symbol, "source": "yahoo_info", "available": False}
    try:
        import yfinance as yf

        info = yf.Ticker(symbol).info or {}
        if not info or info.get("regularMarketPrice") is None and not info.get("marketCap"):
            return payload
        payload.update(
            {
                "available": True,
                "quote_type": info.get("quoteType"),
                "sector": info.get("sector"),
                "industry": info.get("industry"),
                "market_cap": _safe_float(info.get("marketCap")),
                "revenue": _safe_float(info.get("totalRevenue")),
                "eps": _safe_float(info.get("trailingEps")),
                "eps_growth": _safe_float(info.get("earningsGrowth")),
                "net_income": _safe_float(info.get("netIncomeToCommon")),
                "gross_margin": _safe_float(info.get("grossMargins")),
                "forward_pe": _safe_float(info.get("forwardPE")),
                "price_to_sales": _safe_float(info.get("priceToSalesTrailing12Months")),
                "debt_to_equity": _safe_float(info.get("debtToEquity")),
                "description": info.get("longBusinessSummary"),
                "profit_margin": _safe_float(info.get("profitMargins")),
                "operating_margin": _safe_float(info.get("operatingMargins")),
                "revenue_growth": _safe_float(info.get("revenueGrowth")),
                "earnings_growth": _safe_float(info.get("earningsGrowth")),
                "total_cash": _safe_float(info.get("totalCash")),
                "total_debt": _safe_float(info.get("totalDebt")),
                "free_cashflow": _safe_float(info.get("freeCashflow")),
                "trailing_pe": _safe_float(info.get("trailingPE")),
                "beta": _safe_float(info.get("beta")),
                "average_volume": _safe_float(info.get("averageVolume")),
                "short_name": info.get("shortName") or info.get("longName"),
            }
        )
        if str(payload.get("quote_type") or "").upper() == "ETF":
            payload["is_etf"] = True
    except Exception as exc:
        logger.debug("Fundamentals fetch failed for %s: %s", symbol, exc)
    return payload


def fetch_yahoo_fundamentals(ticker: str) -> Dict[str, Any]:
    """Best-effort fundamentals from yfinance; empty dict on failure."""
    return fetch_merged_fundamentals(ticker)


def enrich_company_evaluation(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach Phase H + M1 blueprint company evaluation fields to a scan record."""
    from src.strategy.fundamentals_analyst import apply_fundamentals_blueprint

    ticker = str(record.get("ticker") or "").upper()
    fundamentals = fetch_yahoo_fundamentals(ticker)
    updates = apply_fundamentals_blueprint(record, fundamentals)
    label = updates.get("company_evaluation_label") or "Missing Data"
    _merge_data_sources(record, updates, label, fundamentals)
    updates.pop("_fundamentals_strengths", None)
    updates.pop("_fundamentals_risks", None)
    return updates


def company_watchlist_bonus(record: Dict[str, Any]) -> float:
    label = record.get("company_evaluation_label") or "Missing Data"
    return float(COMPANY_WATCHLIST_BONUS.get(label, 0.0))


def company_opportunity_adjust(record: Dict[str, Any]) -> float:
    label = record.get("company_evaluation_label") or "Missing Data"
    return float(COMPANY_OPPORTUNITY_ADJUST.get(label, 0.0))


def _etf_evaluation(record: Dict[str, Any], fundamentals: Dict[str, Any]) -> Dict[str, Any]:
    market = _score_market_behavior(record)
    sector = record.get("sector") or fundamentals.get("sector") or "Unknown"
    warnings = [
        "ETF / leveraged product — evaluate sector/theme context, not operating company fundamentals",
    ]
    if market < 40:
        warnings.append("Weak ETF trend/volume behavior — confirm sector alignment")

    updates = {
        "company_evaluation_score": None,
        "company_score": None,
        "company_evaluation_label": "ETF / Foundation N/A",
        "business_quality_score": None,
        "growth_story_score": None,
        "financial_risk_score": None,
        "market_behavior_score": market,
        "company_warnings": warnings,
        "company_fundamentals_source": "etf_not_applicable",
        "company_sector_context": sector,
    }
    _merge_data_sources(record, updates, "ETF / Foundation N/A")
    return updates


def _missing_evaluation(record: Dict[str, Any]) -> Dict[str, Any]:
    market = _score_market_behavior(record)
    updates = {
        "company_evaluation_score": None,
        "company_score": None,
        "company_evaluation_label": "Missing Data",
        "business_quality_score": None,
        "growth_story_score": None,
        "financial_risk_score": None,
        "market_behavior_score": market,
        "company_warnings": ["Company fundamentals unavailable — do not infer business quality"],
        "company_fundamentals_source": "missing",
    }
    _merge_data_sources(record, updates, "Missing Data")
    return updates


def _score_business_quality(record: Dict[str, Any], fund: Dict[str, Any]) -> float:
    score = 35.0
    cap = fund.get("market_cap")
    if cap is not None:
        if cap >= 200e9:
            score += 18.0
        elif cap >= 50e9:
            score += 14.0
        elif cap >= 10e9:
            score += 10.0
        elif cap >= 2e9:
            score += 6.0
        else:
            score += 2.0
            if cap < 500e6:
                score -= 5.0

    sector = fund.get("sector") or record.get("sector") or ""
    score += SECTOR_QUALITY.get(str(sector), 4.0)

    margin = fund.get("profit_margin")
    if margin is not None:
        if margin >= 0.20:
            score += 12.0
        elif margin >= 0.10:
            score += 8.0
        elif margin >= 0.03:
            score += 4.0
        elif margin < 0:
            score -= 10.0

    op_margin = fund.get("operating_margin")
    if op_margin is not None and op_margin < 0:
        score -= 6.0

    cash = fund.get("total_cash")
    debt = fund.get("total_debt")
    if cash is not None and debt is not None and debt > 0:
        if cash >= debt:
            score += 8.0
        elif cash >= debt * 0.5:
            score += 3.0
        else:
            score -= 6.0

    fcf = fund.get("free_cashflow")
    if fcf is not None:
        if fcf > 0:
            score += 6.0
        else:
            score -= 8.0

    avg_vol = fund.get("average_volume")
    if avg_vol is not None and avg_vol < 300_000:
        score -= 5.0

    return _clamp(score)


def _score_growth_story(record: Dict[str, Any], fund: Dict[str, Any]) -> float:
    score = 40.0
    rev_g = fund.get("revenue_growth")
    earn_g = fund.get("earnings_growth")

    if rev_g is not None:
        if rev_g >= 0.25:
            score += 22.0
        elif rev_g >= 0.10:
            score += 14.0
        elif rev_g >= 0.03:
            score += 8.0
        elif rev_g < 0:
            score -= 15.0

    if earn_g is not None:
        if earn_g >= 0.20:
            score += 15.0
        elif earn_g >= 0.05:
            score += 8.0
        elif earn_g < 0:
            score -= 10.0

    sector = str(fund.get("sector") or record.get("sector") or "")
    themes = record.get("themes") or []
    theme_text = " ".join(str(t) for t in themes).lower()
    if "ai" in sector.lower() or "semiconductor" in sector.lower() or "ai" in theme_text:
        score += 6.0

    if rev_g is None and earn_g is None:
        score -= 12.0

    return _clamp(score)


def _score_financial_risk(fund: Dict[str, Any]) -> float:
    """Higher = more financial risk (not a quality score)."""
    risk = 25.0
    rev_g = fund.get("revenue_growth")
    if rev_g is not None and rev_g < 0:
        risk += 20.0

    margin = fund.get("profit_margin")
    if margin is not None:
        if margin < 0:
            risk += 18.0
        elif margin < 0.05:
            risk += 10.0

    cash = fund.get("total_cash")
    debt = fund.get("total_debt")
    if cash is not None and debt is not None and debt > cash * 1.5 and debt > 1e9:
        risk += 15.0

    fcf = fund.get("free_cashflow")
    if fcf is not None and fcf < 0:
        risk += 12.0

    pe = fund.get("trailing_pe")
    if pe is not None and pe > 80:
        risk += 8.0

    beta = fund.get("beta")
    if beta is not None and beta > 1.8:
        risk += 6.0

    return _clamp(risk)


def _score_market_behavior(record: Dict[str, Any]) -> float:
    score = 40.0
    tf = record.get("technical_features") or {}
    trend = str(tf.get("trend_strength") or record.get("primary_trend") or "")
    if "strong" in trend.lower():
        score += 18.0
    elif "bull" in trend.lower() or "bear" in trend.lower():
        score += 10.0

    vol_regime = str(tf.get("volume_regime") or "")
    if vol_regime == "high":
        score += 12.0
    elif vol_regime == "low":
        score -= 6.0

    obv = str(tf.get("obv_trend") or "")
    if obv == "rising":
        score += 10.0
    elif obv == "falling":
        score -= 8.0

    rsi = tf.get("rsi")
    if rsi is not None:
        try:
            rsi_f = float(rsi)
            if 45 <= rsi_f <= 65:
                score += 6.0
            elif rsi_f > 78 or rsi_f < 22:
                score -= 5.0
        except (TypeError, ValueError):
            pass

    bias = record.get("trade_bias")
    setup = record.get("setup_label")
    if setup in ("A", "B") and bias in ("long", "short"):
        score += 8.0

    if record.get("data_freshness") in ("realtime", "recent"):
        score += 4.0

    return _clamp(score)


def _composite_score(
    business: float,
    growth: float,
    fin_risk: float,
    market: float,
) -> float:
    risk_adjusted = max(0.0, 100.0 - fin_risk)
    raw = business * 0.35 + growth * 0.25 + risk_adjusted * 0.20 + market * 0.20
    return _clamp(raw)


def _classify_label(
    composite: float,
    fin_risk: float,
    fund: Dict[str, Any],
    business: float,
    growth: float,
) -> Tuple[str, List[str]]:
    warnings: List[str] = []

    if fin_risk >= 70:
        warnings.append("Elevated financial risk — debt, margins, or declining revenue")
    if business < 40:
        warnings.append("Weak business quality vs peers — verify before sizing")
    if growth < 35:
        warnings.append("Weak growth story — move may be technical/hype only")
    if fund.get("profit_margin") is not None and fund["profit_margin"] < 0:
        warnings.append("Negative profitability — foundation not supportive")
    if fund.get("revenue_growth") is not None and fund["revenue_growth"] < -0.05:
        warnings.append("Declining revenue trend")

    if composite < 30 or (fin_risk >= 75 and business < 45):
        return "Avoid / Broken Story", warnings

    for label, threshold in LABEL_SCORE_THRESHOLDS:
        if composite >= threshold:
            return label, warnings

    return "Avoid / Broken Story", warnings


def _fundamentals_source_label(fundamentals: Dict[str, Any]) -> str:
    srcs = fundamentals.get("fundamentals_sources") or []
    if "alpha_vantage" in srcs and "yahoo" in srcs:
        return "yahoo+alpha_vantage"
    if "alpha_vantage" in srcs:
        return "alpha_vantage"
    if fundamentals.get("available"):
        return "yahoo_info_partial"
    return "missing"


def _merge_data_sources(
    record: Dict[str, Any],
    updates: Dict[str, Any],
    label: str,
    fundamentals: Optional[Dict[str, Any]] = None,
) -> None:
    sources = dict(record.get("data_sources") or {})
    if label == "ETF / Foundation N/A":
        sources["fundamentals"] = "etf_not_applicable"
    elif label == "Missing Data":
        sources["fundamentals"] = "missing"
    else:
        sources["fundamentals"] = _fundamentals_source_label(fundamentals or {})
    updates["data_sources"] = sources

    integrations = dict(record.get("data_integrations") or {})
    integrations["fundamentals"] = sources["fundamentals"]
    updates["data_integrations"] = integrations


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        val = float(value)
        if val != val:
            return None
        return val
    except (TypeError, ValueError):
        return None


def _clamp(score: float) -> float:
    return round(max(0.0, min(score, 100.0)), 2)


def format_company_console_line(record: Dict[str, Any]) -> str:
    label = record.get("company_evaluation_label", "Missing Data")
    score = record.get("company_evaluation_score")
    score_txt = f"{score:.0f}" if score is not None else "N/A"
    warns = record.get("company_warnings") or []
    warn_txt = f" | ⚠ {warns[0]}" if warns else ""
    ticker = record.get("ticker") or "?"
    return f"      {ticker} | Company: {label} ({score_txt}){warn_txt}"
