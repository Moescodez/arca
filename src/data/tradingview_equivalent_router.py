"""TV-MIRROR1 — TradingView-equivalent data router using allowed machine-readable sources only."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.tradingview_equivalent_field_map import canonical_names_for_group, fields_for_group
from src.data.canonical_field_resolver import resolve_field_group

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
TV_CACHE = ROOT / "data" / "cache" / "tv_equivalent"

SOURCE_PRIORITY = [
    "sec_edgar",
    "alpha_vantage",
    "yahoo_finance",
    "finnhub",
    "polygon",
    "local_ohlcv_cache",
    "local_pattern_engine",
    "local_universe_scan",
    "newsapi",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _empty_group(ticker: str, field_group: str) -> Dict[str, Any]:
    return {
        "ticker": ticker.upper(),
        "field_group": field_group,
        "fetched_at": _now_iso(),
        "canonical_values": {},
        "provider_values": {},
        "sources_checked": [],
        "sources_failed": [],
        "source_agreement": "Missing",
        "missing_fields": canonical_names_for_group(field_group),
        "conflicting_fields": [],
        "single_source_fields": [],
        "staleness": {},
        "freshness_score": 0.0,
        "confidence_score": 0.0,
        "used_for_analysis": False,
        "blocking_warnings": ["No data fetched"],
        "tradingview_pull_status": "display_only_not_pulled",
        "research_only": True,
    }


def _finalize_group(
    ticker: str,
    field_group: str,
    provider_payloads: Dict[str, Dict[str, Any]],
    *,
    sources_checked: List[str],
    sources_failed: List[str],
    blocking: Optional[List[str]] = None,
) -> Dict[str, Any]:
    field_names = canonical_names_for_group(field_group)
    resolved = resolve_field_group(field_names, provider_payloads, source_priority=SOURCE_PRIORITY)
    agreement = "Missing"
    if resolved["conflicting_fields"]:
        agreement = "Conflict"
    elif resolved["missing_fields"] and len(resolved["missing_fields"]) < len(field_names):
        agreement = "Partial"
    elif not resolved["missing_fields"] and resolved["single_source_fields"]:
        agreement = "Single Source"
    elif not resolved["missing_fields"]:
        agreement = "Confirmed"

    return {
        "ticker": ticker.upper(),
        "field_group": field_group,
        "fetched_at": _now_iso(),
        "canonical_values": resolved["canonical_values"],
        "field_resolutions": resolved["field_resolutions"],
        "provider_values": {src: {k: v for k, v in p.items() if not k.startswith("_")} for src, p in provider_payloads.items()},
        "sources_checked": sources_checked,
        "sources_failed": sources_failed,
        "source_agreement": agreement,
        "missing_fields": resolved["missing_fields"],
        "conflicting_fields": resolved["conflicting_fields"],
        "single_source_fields": resolved["single_source_fields"],
        "staleness": {src: p.get("_meta", {}).get("fetched_at") for src, p in provider_payloads.items()},
        "freshness_score": resolved["freshness_score"],
        "confidence_score": resolved["confidence_score"],
        "used_for_analysis": agreement in ("Confirmed", "Single Source", "Partial"),
        "blocking_warnings": blocking or [],
        "tradingview_pull_status": "official_external_source_available",
        "research_only": True,
    }


def _yahoo_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.strategy.company_evaluation import fetch_yahoo_fundamentals

        raw = fetch_yahoo_fundamentals(ticker)
        if not raw.get("available"):
            return {}
        return {
            "ticker": ticker.upper(),
            "company_name": raw.get("short_name") or raw.get("name"),
            "exchange": raw.get("exchange"),
            "sector": raw.get("sector"),
            "industry": raw.get("industry"),
            "market_cap": raw.get("market_cap"),
            "price": raw.get("current_price") or raw.get("regular_market_price"),
            "change_pct": raw.get("regular_market_change_pct"),
            "volume": raw.get("volume"),
            "beta": raw.get("beta"),
            "dividend_yield": raw.get("dividend_yield"),
            "eps_diluted_ttm": raw.get("eps") or raw.get("trailing_eps"),
            "eps_diluted_growth_yoy": raw.get("earnings_growth"),
            "pe_ratio": raw.get("trailing_pe"),
            "trailing_pe": raw.get("trailing_pe"),
            "forward_pe": raw.get("forward_pe"),
            "price_to_sales": raw.get("price_to_sales"),
            "price_to_book": raw.get("price_to_book"),
            "peg_ratio": raw.get("peg_ratio"),
            "enterprise_value": raw.get("enterprise_value"),
            "ev_to_ebitda": raw.get("enterprise_to_ebitda"),
            "gross_margin": raw.get("gross_margin"),
            "operating_margin": raw.get("operating_margin"),
            "net_margin": raw.get("profit_margin"),
            "return_on_assets": raw.get("return_on_assets"),
            "return_on_equity": raw.get("return_on_equity"),
            "total_revenue": raw.get("revenue") or raw.get("total_revenue"),
            "revenue_growth_yoy": raw.get("revenue_growth"),
            "net_income": raw.get("net_income"),
            "eps_diluted": raw.get("eps") or raw.get("trailing_eps"),
            "ebitda": raw.get("ebitda"),
            "cash_and_equivalents": raw.get("total_cash") or raw.get("cash"),
            "total_debt": raw.get("total_debt") or raw.get("debt"),
            "debt_to_equity": raw.get("debt_to_equity"),
            "current_ratio": raw.get("current_ratio"),
            "free_cash_flow": raw.get("free_cashflow") or raw.get("free_cash_flow"),
            "operating_cash_flow": raw.get("operating_cashflow"),
            "analyst_rating_consensus": raw.get("recommendation_key"),
            "average_price_target": raw.get("target_mean_price"),
            "forward_eps_estimate": raw.get("forward_eps"),
            "shares_outstanding": raw.get("shares_outstanding"),
            "_meta": {"fetched_at": _now_iso(), "period_type": "TTM"},
        }
    except Exception as exc:
        logger.debug("Yahoo TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _alpha_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data_fetchers.alpha_vantage_fetcher import AlphaVantageFetcher

        av = AlphaVantageFetcher().fetch_overview(ticker)
        if not av.get("available"):
            return {}
        return {
            "sector": av.get("sector"),
            "industry": av.get("industry"),
            "market_cap": av.get("market_cap"),
            "eps_diluted_ttm": av.get("eps"),
            "eps_diluted_growth_yoy": av.get("earnings_growth"),
            "pe_ratio": av.get("trailing_pe"),
            "trailing_pe": av.get("trailing_pe"),
            "gross_margin": av.get("profit_margin"),
            "operating_margin": av.get("operating_margin"),
            "revenue_growth_yoy": av.get("revenue_growth"),
            "beta": av.get("beta"),
            "_meta": {"fetched_at": _now_iso(), "period_type": "TTM"},
        }
    except Exception as exc:
        logger.debug("Alpha Vantage TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _finnhub_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        fh = FinnhubDataFetcher()
        profile = fh.get_company_profile(ticker)
        return {
            "company_name": profile.get("name"),
            "sector": profile.get("sector"),
            "industry": profile.get("industry"),
            "market_cap": profile.get("market_cap"),
            "_meta": {"fetched_at": _now_iso()},
        }
    except Exception as exc:
        logger.debug("Finnhub TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _price_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data.multi_source_fetcher import fetch_price_multi_source, fetch_ohlcv_multi_source

        price = fetch_price_multi_source(ticker, refresh=False)
        ohlcv = fetch_ohlcv_multi_source(ticker, refresh=False)
        corr = price.get("corroborated") or {}
        o_corr = ohlcv.get("corroborated") or {}
        return {
            "price": corr.get("canonical_value"),
            "current_price": corr.get("canonical_value"),
            "volume": o_corr.get("volume"),
            "_meta": {"fetched_at": _now_iso()},
        }
    except Exception as exc:
        logger.debug("Price TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _technicals_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
        from src.processors.indicators import IndicatorEngine

        df = YahooDataFetcher(cache_ttl=300).get_data(ticker, "6mo", "1d")
        if df is None or df.empty:
            return {}
        snap = IndicatorEngine().calculate(df, ticker)
        rel_vol = None
        if len(df) >= 21 and "Volume" in df.columns:
            rel_vol = round(float(df["Volume"].iloc[-1] / df["Volume"].iloc[-21:-1].mean()), 4)
        return {
            "current_price": snap.price,
            "ema_20": snap.ema_20,
            "ema_50": snap.ema_50,
            "ema_200": snap.ema_200,
            "rsi": snap.rsi,
            "atr": snap.atr,
            "relative_volume": rel_vol,
            "support_levels": [snap.support] if snap.support else [],
            "resistance_levels": [snap.resistance] if snap.resistance else [],
            "_meta": {"fetched_at": _now_iso(), "period_type": "daily"},
        }
    except Exception as exc:
        logger.debug("Technicals TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _earnings_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.earnings_runup_study import _alpha_vantage_earnings_events, _merge_earnings_events

        events, _ = _merge_earnings_events(ticker)
        if not events:
            return {}
        from datetime import datetime as dt

        today = dt.now().date()
        past = [e for e in events if e.get("earnings_date") and e["earnings_date"] <= today.isoformat()]
        future = [e for e in events if e.get("earnings_date") and e["earnings_date"] > today.isoformat()]
        latest = past[-1] if past else {}
        nxt = future[0] if future else {}
        return {
            "last_earnings_date": latest.get("earnings_date"),
            "next_earnings_date": nxt.get("earnings_date"),
            "reported_date": latest.get("earnings_date"),
            "report_time": latest.get("actual_release_timing"),
            "fiscal_quarter": latest.get("fiscal_quarter"),
            "eps_actual": latest.get("eps_actual"),
            "eps_estimate": latest.get("eps_estimate"),
            "eps_surprise_pct": latest.get("eps_surprise_pct"),
            "revenue_actual": latest.get("revenue_actual"),
            "revenue_estimate": latest.get("revenue_estimate"),
            "earnings_calendar_events": events[:8],
            "_meta": {
                "fetched_at": _now_iso(),
                "fields": {
                    "reported_date": {"reported_date": latest.get("earnings_date"), "period_type": "event"},
                    "eps_actual": {"period_type": "quarterly", "is_estimate": False},
                    "eps_estimate": {"period_type": "quarterly", "is_estimate": True},
                },
            },
        }
    except Exception as exc:
        logger.debug("Earnings TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _options_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data.multi_source_fetcher import fetch_options_multi_source

        opts = fetch_options_multi_source(ticker, refresh=False)
        if opts.get("status") == "Missing":
            return {
                "options_data_status": "MANUAL_REVIEW_REQUIRED",
                "_meta": {"fetched_at": _now_iso()},
            }
        exps = opts.get("expirations") or []
        return {
            "expiration": exps[0] if exps else None,
            "options_data_status": "PARTIAL_CHAIN" if exps else "MANUAL_REVIEW_REQUIRED",
            "chain_available": opts.get("chain_available"),
            "_meta": {"fetched_at": _now_iso()},
        }
    except Exception as exc:
        logger.debug("Options TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {"options_data_status": "MANUAL_REVIEW_REQUIRED", "_meta": {"fetched_at": _now_iso()}}


def _news_payload(ticker: str) -> Dict[str, Any]:
    try:
        from src.data.multi_source_fetcher import fetch_news_multi_source

        news = fetch_news_multi_source(ticker, refresh=False)
        items = news.get("items") or []
        return {
            "company_news": items[:8],
            "_meta": {"fetched_at": _now_iso()},
        }
    except Exception as exc:
        logger.debug("News TV-equivalent fetch failed for %s: %s", ticker, exc)
        return {}


def _sec_payload(ticker: str) -> Dict[str, Any]:
    try:
        path = ROOT / "data" / "cache" / "sec" / f"{ticker.upper()}_sec_summary.json"
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "sec_8k_events": data.get("recent_8k") or data.get("filings") or [],
            "_meta": {"fetched_at": data.get("fetched_at") or _now_iso()},
        }
    except Exception:
        return {}


def fetch_tv_equivalent_overview(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    checked, failed, payloads = [], [], {}
    for name, fn in (
        ("yahoo_finance", _yahoo_payload),
        ("alpha_vantage", _alpha_payload),
        ("finnhub", _finnhub_payload),
        ("polygon", _price_payload),
    ):
        checked.append(name)
        data = fn(sym)
        if data:
            payloads[name] = data
        else:
            failed.append(name)
    return _finalize_group(sym, "overview", payloads, sources_checked=checked, sources_failed=failed)


def fetch_tv_equivalent_valuation(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    for name, fn in (("yahoo_finance", _yahoo_payload), ("alpha_vantage", _alpha_payload)):
        data = fn(sym)
        if data:
            payloads[name] = data
    return _finalize_group(sym, "valuation", payloads, sources_checked=list(payloads) or ["yahoo_finance"], sources_failed=[])


def fetch_tv_equivalent_profitability(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    for name, fn in (("yahoo_finance", _yahoo_payload), ("alpha_vantage", _alpha_payload)):
        data = fn(sym)
        if data:
            payloads[name] = data
    return _finalize_group(sym, "profitability", payloads, sources_checked=list(payloads) or ["yahoo_finance"], sources_failed=[])


def fetch_tv_equivalent_income_statement(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    y = _yahoo_payload(sym)
    if y:
        payloads["yahoo_finance"] = y
    a = _alpha_payload(sym)
    if a:
        payloads["alpha_vantage"] = a
    blocking = []
    if not payloads:
        blocking.append("Income statement fields require Yahoo/Alpha/SEC — none available")
    return _finalize_group(sym, "income_statement", payloads, sources_checked=list(payloads), sources_failed=[], blocking=blocking)


def fetch_tv_equivalent_balance_sheet(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    y = _yahoo_payload(sym)
    if y:
        payloads["yahoo_finance"] = y
    return _finalize_group(sym, "balance_sheet", payloads, sources_checked=["yahoo_finance"], sources_failed=[])


def fetch_tv_equivalent_cash_flow(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    y = _yahoo_payload(sym)
    if y:
        payloads["yahoo_finance"] = y
    return _finalize_group(sym, "cash_flow", payloads, sources_checked=["yahoo_finance"], sources_failed=[])


def fetch_tv_equivalent_earnings(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    e = _earnings_payload(sym)
    if e:
        payloads["alpha_vantage"] = e
    return _finalize_group(sym, "earnings", payloads, sources_checked=["alpha_vantage", "finnhub"], sources_failed=[])


def fetch_tv_equivalent_estimates(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    y = _yahoo_payload(sym)
    if y:
        payloads["yahoo_finance"] = y
    blocking = ["Analyst targets are labeled separately — not system targets"]
    return _finalize_group(sym, "estimates", payloads, sources_checked=["yahoo_finance"], sources_failed=[], blocking=blocking)


def fetch_tv_equivalent_technicals(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    t = _technicals_payload(sym)
    if t:
        payloads["local_ohlcv_cache"] = t
    return _finalize_group(sym, "technicals", payloads, sources_checked=["local_ohlcv_cache"], sources_failed=[])


def fetch_tv_equivalent_options(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    o = _options_payload(sym)
    payloads["yahoo_finance"] = o
    blocking = []
    if o.get("options_data_status") == "MANUAL_REVIEW_REQUIRED":
        blocking.append("Options chain unavailable — manual review required")
    return _finalize_group(sym, "options", payloads, sources_checked=["yahoo_finance", "polygon"], sources_failed=[], blocking=blocking)


def fetch_tv_equivalent_market_movers(universe: Optional[List[str]] = None) -> Dict[str, Any]:
    tickers = universe or ["SPY", "QQQ", "SMH", "PLTR", "NVDA", "AMD"]
    movers: List[Dict[str, Any]] = []
    for t in tickers:
        y = _yahoo_payload(t)
        if y.get("change_pct") is not None:
            movers.append({"ticker": t, "change_pct": y.get("change_pct"), "price": y.get("price")})
    movers.sort(key=lambda x: float(x.get("change_pct") or 0), reverse=True)
    payloads = {
        "local_universe_scan": {
            "top_gainers": movers[:5],
            "top_losers": list(reversed(movers[-5:])) if len(movers) >= 5 else [],
            "unusual_volume": [],
            "_meta": {"fetched_at": _now_iso()},
        }
    }
    return _finalize_group("UNIVERSE", "market_movers", payloads, sources_checked=["local_universe_scan"], sources_failed=[])


def fetch_tv_equivalent_news(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    payloads = {}
    n = _news_payload(sym)
    if n:
        payloads["finnhub"] = n
    s = _sec_payload(sym)
    if s:
        payloads["sec_edgar"] = s
    e = _earnings_payload(sym)
    if e:
        payloads["alpha_vantage"] = {"earnings_calendar_events": e.get("earnings_calendar_events"), "_meta": e.get("_meta")}
    return _finalize_group(sym, "news", payloads, sources_checked=list(payloads), sources_failed=[])


GROUP_FETCHERS = {
    "overview": fetch_tv_equivalent_overview,
    "valuation": fetch_tv_equivalent_valuation,
    "profitability": fetch_tv_equivalent_profitability,
    "income_statement": fetch_tv_equivalent_income_statement,
    "balance_sheet": fetch_tv_equivalent_balance_sheet,
    "cash_flow": fetch_tv_equivalent_cash_flow,
    "earnings": fetch_tv_equivalent_earnings,
    "estimates": fetch_tv_equivalent_estimates,
    "technicals": fetch_tv_equivalent_technicals,
    "options": fetch_tv_equivalent_options,
    "news": fetch_tv_equivalent_news,
}


def write_tv_equivalent_cache(ticker: str, field_group: str, payload: Dict[str, Any]) -> Path:
    TV_CACHE.mkdir(parents=True, exist_ok=True)
    path = TV_CACHE / f"{ticker.upper()}_{field_group}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def load_tv_equivalent_cache(ticker: str, field_group: str) -> Optional[Dict[str, Any]]:
    path = TV_CACHE / f"{ticker.upper()}_{field_group}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def refresh_tv_equivalent_ticker(ticker: str, *, groups: Optional[List[str]] = None) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    use_groups = groups or list(GROUP_FETCHERS.keys())
    results: Dict[str, Any] = {"ticker": sym, "groups": {}, "paths": {}}
    for g in use_groups:
        fn = GROUP_FETCHERS.get(g)
        if not fn:
            continue
        payload = fn(sym)
        path = write_tv_equivalent_cache(sym, g, payload)
        results["groups"][g] = payload
        results["paths"][g] = str(path)
    return results
