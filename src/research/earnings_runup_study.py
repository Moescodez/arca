"""EARNINGS-RUNUP1/2 — historical pre/post earnings behavior and conditional edge study (research-only)."""

from __future__ import annotations

import csv
import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
CACHE_DIR = ROOT / ".cache"

try:
    from src.config import settings as _settings  # noqa: F401 — loads .env
except Exception:
    pass

PRE_WINDOWS = (30, 20, 10, 5)
POST_WINDOWS = (1, 5, 10)
MIN_SAMPLE_EVENTS = 6

RESULT_LABELS = (
    "Strong Pre-Earnings Run-Up",
    "Moderate Pre-Earnings Run-Up",
    "No Run-Up",
    "Pre-Earnings Fade",
    "Mixed",
)

HYPOTHESIS_LABELS = (
    "Hypothesis supported",
    "Hypothesis partially supported",
    "Hypothesis not supported",
    "Insufficient sample",
)

CONDITIONAL_EDGE_LABELS = (
    "Conditional edge supported",
    "Conditional edge partially supported",
    "No conditional edge",
    "Insufficient sample",
)

SAMPLE_QUALITY_LABELS = ("Strong sample", "Limited sample", "Too small")

VIX_RISK_THRESHOLD = 25.0
EMA_EXTENSION_MAX_PCT = 15.0
SUPPORT_DISTANCE_MAX_PCT = 15.0

CONDITION_DEFINITIONS: List[Dict[str, str]] = [
    {"key": "above_20_ema", "category": "technical", "label": "Price above 20 EMA"},
    {"key": "above_50_ema", "category": "technical", "label": "Price above 50 EMA"},
    {"key": "above_200_ema", "category": "technical", "label": "Price above 200 EMA"},
    {"key": "ema20_above_ema50", "category": "technical", "label": "20 EMA above 50 EMA"},
    {"key": "ema50_above_ema200", "category": "technical", "label": "50 EMA above 200 EMA"},
    {"key": "return_10d_positive", "category": "momentum", "label": "10-day return positive"},
    {"key": "return_20d_positive", "category": "momentum", "label": "20-day return positive"},
    {"key": "return_30d_positive", "category": "momentum", "label": "30-day return positive"},
    {"key": "relative_strength_qqq_positive", "category": "momentum", "label": "Relative strength vs QQQ positive"},
    {"key": "volume_above_20d_avg", "category": "volume", "label": "Pre-earnings volume above 20-day average"},
    {"key": "volume_expansion", "category": "volume", "label": "Volume expansion flag"},
    {"key": "qqq_positive_pre30", "category": "market_regime", "label": "QQQ positive over 30d pre-earnings"},
    {"key": "spy_positive_pre30", "category": "market_regime", "label": "SPY positive over 30d pre-earnings"},
    {"key": "vix_below_threshold", "category": "market_regime", "label": "VIX below risk threshold"},
    {"key": "smh_positive_pre30", "category": "market_regime", "label": "SMH positive over 30d pre-earnings"},
    {"key": "prior_quarter_beat", "category": "earnings_quality", "label": "Prior quarter EPS beat"},
    {"key": "prior_eps_surprise_positive", "category": "earnings_quality", "label": "Prior quarter EPS surprise positive"},
    {"key": "not_extended_above_50ema", "category": "valuation_risk", "label": "Price not extended far above 50 EMA"},
    {"key": "invalidation_distance_reasonable", "category": "valuation_risk", "label": "Invalidation distance reasonable"},
]


def _to_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return pd.Timestamp(value).date()
    except Exception:
        return None


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    out.index = pd.to_datetime(out.index)
    if getattr(out.index, "tz", None) is not None:
        out.index = out.index.tz_localize(None)
    out = out.sort_index()
    for col in ("Open", "High", "Low", "Close", "Volume"):
        if col not in out.columns:
            for alt in (col.lower(), col.upper()):
                if alt in out.columns:
                    out[col] = out[alt]
                    break
    return out


def _fetch_ohlcv(ticker: str, period: str = "max") -> Tuple[pd.DataFrame, str]:
    try:
        from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

        meta = YahooDataFetcher(cache_ttl=300).get_data_with_meta(ticker, period=period, interval="1d")
        df = _normalize_ohlcv(meta.dataframe if meta.dataframe is not None else pd.DataFrame())
        source = meta.source or "yahoo"
        return df, source
    except Exception as exc:
        logger.debug("OHLCV fetch failed for %s: %s", ticker, exc)
        return pd.DataFrame(), "missing"


def _fiscal_quarter_label(fiscal_end: Optional[date]) -> Optional[str]:
    if fiscal_end is None:
        return None
    quarter = (fiscal_end.month - 1) // 3 + 1
    return f"Q{quarter} {fiscal_end.year}"


def _alpha_vantage_earnings_events(ticker: str) -> List[Dict[str, Any]]:
    """Release dates from Alpha Vantage reportedDate — not fiscalDateEnding."""
    events: List[Dict[str, Any]] = []
    cache_path = CACHE_DIR / f"alpha_earnings_{ticker.upper()}.json"
    data: Optional[Dict[str, Any]] = None
    try:
        if cache_path.exists() and time.time() - cache_path.stat().st_mtime < 6 * 3600:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        data = None

    if data is None:
        import os

        api_key = (os.getenv("ALPHA_VANTAGE_API_KEY") or "").strip()
        if not api_key:
            return events
        try:
            import requests

            resp = requests.get(
                "https://www.alphavantage.co/query",
                params={"function": "EARNINGS", "symbol": ticker.upper(), "apikey": api_key},
                timeout=30,
            )
            data = resp.json() if resp.ok else {}
            if data and "quarterlyEarnings" in data:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(data), encoding="utf-8")
        except Exception as exc:
            logger.debug("Alpha Vantage earnings failed for %s: %s", ticker, exc)
            return events

    for row in (data or {}).get("quarterlyEarnings") or []:
        reported = _to_date(row.get("reportedDate"))
        if reported is None:
            continue
        fiscal_end = _to_date(row.get("fiscalDateEnding"))
        rt = str(row.get("reportTime") or "").lower()
        timing = "unknown"
        if "pre" in rt:
            timing = "premarket"
        elif "post" in rt:
            timing = "after-hours"
        eps_actual = _safe_float(row.get("reportedEPS"))
        eps_estimate = _safe_float(row.get("estimatedEPS"))
        surprise_pct = _safe_float(row.get("surprisePercentage"))
        events.append(
            {
                "earnings_date": reported.isoformat(),
                "fiscal_quarter": _fiscal_quarter_label(fiscal_end),
                "fiscal_period_end": fiscal_end.isoformat() if fiscal_end else None,
                "actual_release_timing": timing,
                "eps_actual": eps_actual,
                "eps_estimate": eps_estimate,
                "eps_surprise_pct": surprise_pct,
                "source": "alpha_vantage_reported_date",
            }
        )
    return events


def _read_finnhub_cache_events(ticker: str) -> List[Dict[str, Any]]:
    """Read stale Finnhub calendar cache files (release dates only)."""
    events: List[Dict[str, Any]] = []
    sym = ticker.upper()
    pattern = f'finnhub__calendar_earnings_{{"from":*"{sym}"*'
    for path in CACHE_DIR.glob("finnhub__calendar_earnings_*.json"):
        if sym not in path.name:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for row in payload.get("earningsCalendar") or []:
            if str(row.get("symbol", "")).upper() != sym:
                continue
            d = _to_date(row.get("date"))
            if d is None:
                continue
            hour = str(row.get("hour") or "").strip().lower()
            timing = "unknown"
            if hour in ("bmo", "before market open", "am"):
                timing = "premarket"
            elif hour in ("amc", "after market close", "pm"):
                timing = "after-hours"
            q = row.get("quarter")
            yr = row.get("year")
            events.append(
                {
                    "earnings_date": d.isoformat(),
                    "fiscal_quarter": f"Q{q} {yr}" if q and yr else None,
                    "actual_release_timing": timing,
                    "eps_actual": _safe_float(row.get("epsActual")),
                    "eps_estimate": _safe_float(row.get("epsEstimate")),
                    "source": "finnhub_cache",
                }
            )
    return events


def _yahoo_earnings_events(ticker: str) -> List[Dict[str, Any]]:
    """Release dates from Yahoo — not fiscal period-end fields."""
    events: List[Dict[str, Any]] = []
    try:
        import yfinance as yf

        t = yf.Ticker(ticker)
        ed = getattr(t, "earnings_dates", None)
        if ed is not None and not (hasattr(ed, "empty") and ed.empty):
            for idx, row in ed.iterrows():
                d = _to_date(idx)
                if d is None:
                    continue
                events.append(
                    {
                        "earnings_date": d.isoformat(),
                        "fiscal_quarter": None,
                        "actual_release_timing": "unknown",
                        "eps_actual": _safe_float(row.get("Reported EPS") if hasattr(row, "get") else None),
                        "eps_estimate": _safe_float(row.get("EPS Estimate") if hasattr(row, "get") else None),
                        "source": "yahoo_earnings_dates",
                    }
                )
        else:
            cal = getattr(t, "calendar", None)
            if isinstance(cal, dict) and cal.get("Earnings Date"):
                raw = cal["Earnings Date"]
                items = raw if isinstance(raw, list) else [raw]
                for item in items:
                    d = _to_date(item)
                    if d:
                        events.append(
                            {
                                "earnings_date": d.isoformat(),
                                "fiscal_quarter": None,
                                "actual_release_timing": "unknown",
                                "source": "yahoo_calendar",
                            }
                        )
    except Exception as exc:
        logger.debug("Yahoo earnings events failed for %s: %s", ticker, exc)
    return events


def _finnhub_earnings_events(ticker: str, start: date, end: date) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    try:
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        fh = FinnhubDataFetcher()
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + timedelta(days=330), end)
            rows = fh.get_earnings_calendar(
                ticker,
                chunk_start.isoformat(),
                chunk_end.isoformat(),
            )
            for row in rows or []:
                d = _to_date(row.get("date"))
                if d is None:
                    continue
                hour = str(row.get("hour") or "").strip().lower()
                timing = "unknown"
                if hour in ("bmo", "before market open", "am"):
                    timing = "premarket"
                elif hour in ("amc", "after market close", "pm"):
                    timing = "after-hours"
                q = row.get("quarter")
                yr = row.get("year")
                fiscal = f"Q{q} {yr}" if q and yr else None
                events.append(
                    {
                        "earnings_date": d.isoformat(),
                        "fiscal_quarter": fiscal,
                        "actual_release_timing": timing,
                        "eps_actual": _safe_float(row.get("epsActual")),
                        "eps_estimate": _safe_float(row.get("epsEstimate")),
                        "revenue_actual": _safe_float(row.get("revenueActual")),
                        "revenue_estimate": _safe_float(row.get("revenueEstimate")),
                        "source": "finnhub_calendar",
                    }
                )
            chunk_start = chunk_end + timedelta(days=1)
    except Exception as exc:
        logger.debug("Finnhub earnings events failed for %s: %s", ticker, exc)
    return events


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
        if np.isnan(f):
            return None
        return round(f, 6)
    except (TypeError, ValueError):
        return None


def _merge_earnings_events(
    ticker: str,
    *,
    listing_date: Optional[date] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Merge release-date sources via persistent earnings history cache."""
    from src.data.earnings_history.queries import get_earnings_events

    events, warnings, _ = get_earnings_events(ticker, past_only=True, refresh_if_stale=True)
    if listing_date:
        filtered = []
        for ev in events:
            d = _to_date(ev.get("earnings_date"))
            if d is None or d >= listing_date:
                filtered.append(ev)
        events = filtered
    if not events and not warnings:
        warnings.append("No earnings history in cache — run: python main.py refresh-earnings-history --tickers " + ticker.upper())
    return events, warnings


def _session_index(df: pd.DataFrame, earn_date: date) -> Optional[int]:
    """First trading session on or after the calendar earnings date."""
    if df.empty:
        return None
    idx_dates = pd.Series(df.index.date, index=range(len(df)))
    matches = idx_dates[idx_dates >= earn_date]
    if matches.empty:
        return None
    return int(matches.index[0])


def _price_at(df: pd.DataFrame, session_idx: int) -> Optional[float]:
    if df.empty or session_idx < 0 or session_idx >= len(df):
        return None
    val = df.iloc[session_idx].get("Close")
    return _safe_float(val)


def _return_pct(start: Optional[float], end: Optional[float]) -> Optional[float]:
    if start is None or end is None or start == 0:
        return None
    return round((end / start - 1.0) * 100.0, 4)


def _window_return(df: pd.DataFrame, start_idx: int, end_idx: int) -> Optional[float]:
    if start_idx < 0 or end_idx >= len(df) or start_idx >= end_idx:
        return None
    return _return_pct(_price_at(df, start_idx), _price_at(df, end_idx))


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _compute_emas(df: pd.DataFrame, session_idx: int) -> Dict[str, Any]:
    if df.empty or session_idx < 0:
        return {
            "above_20_ema": None,
            "above_50_ema": None,
            "above_200_ema": None,
            "trend_before_earnings": None,
        }
    closes = df["Close"].astype(float)
    ema20 = _ema(closes, 20)
    ema50 = _ema(closes, 50)
    ema200 = _ema(closes, 200)
    close = float(closes.iloc[session_idx])
    trend = None
    if session_idx >= 30:
        prior = float(closes.iloc[session_idx - 30])
        if close > prior * 1.02:
            trend = "uptrend"
        elif close < prior * 0.98:
            trend = "downtrend"
        else:
            trend = "sideways"
    return {
        "above_20_ema": close > float(ema20.iloc[session_idx]) if session_idx >= 19 else None,
        "above_50_ema": close > float(ema50.iloc[session_idx]) if session_idx >= 49 else None,
        "above_200_ema": close > float(ema200.iloc[session_idx]) if session_idx >= 199 else None,
        "trend_before_earnings": trend,
        "ema20": round(float(ema20.iloc[session_idx]), 4) if session_idx >= 19 else None,
        "ema50": round(float(ema50.iloc[session_idx]), 4) if session_idx >= 49 else None,
        "ema200": round(float(ema200.iloc[session_idx]), 4) if session_idx >= 199 else None,
    }


def _volume_metrics(df: pd.DataFrame, start_idx: int, end_idx: int) -> Dict[str, Any]:
    if df.empty or start_idx < 0 or end_idx >= len(df) or start_idx > end_idx:
        return {
            "avg_volume_pre_window": None,
            "volume_vs_20d_avg": None,
            "volume_expansion": None,
        }
    window = df.iloc[start_idx : end_idx + 1]
    if "Volume" not in window.columns or window.empty:
        return {
            "avg_volume_pre_window": None,
            "volume_vs_20d_avg": None,
            "volume_expansion": None,
        }
    avg_pre = float(window["Volume"].mean())
    baseline_start = max(0, start_idx - 20)
    baseline = df.iloc[baseline_start:start_idx]["Volume"] if start_idx > 0 else pd.Series(dtype=float)
    baseline_avg = float(baseline.mean()) if not baseline.empty else None
    ratio = round(avg_pre / baseline_avg, 4) if baseline_avg and baseline_avg > 0 else None
    expansion = bool(ratio is not None and ratio >= 1.2)
    return {
        "avg_volume_pre_window": round(avg_pre, 2) if avg_pre else None,
        "volume_vs_20d_avg": ratio,
        "volume_expansion": expansion,
    }


def _label_pre_runup(return_30d_pre: Optional[float]) -> str:
    if return_30d_pre is None:
        return "Mixed"
    if return_30d_pre >= 10.0:
        return "Strong Pre-Earnings Run-Up"
    if return_30d_pre >= 3.0:
        return "Moderate Pre-Earnings Run-Up"
    if return_30d_pre <= -3.0:
        return "Pre-Earnings Fade"
    return "No Run-Up"


def _analyze_event(
    event: Dict[str, Any],
    ticker_df: pd.DataFrame,
    spy_df: pd.DataFrame,
    qqq_df: pd.DataFrame,
    *,
    primary_window: int = 30,
    key_levels: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    earn_dt = _to_date(event.get("earnings_date"))
    row: Dict[str, Any] = {
        "earnings_date": event.get("earnings_date"),
        "fiscal_quarter": event.get("fiscal_quarter"),
        "actual_release_timing": event.get("actual_release_timing") or "unknown",
        "data_source": event.get("source"),
        "eps_actual": event.get("eps_actual"),
        "eps_estimate": event.get("eps_estimate"),
        "revenue_actual": event.get("revenue_actual"),
        "revenue_estimate": event.get("revenue_estimate"),
        "status": "ok",
    }

    if earn_dt is None:
        row["status"] = "missing_earnings_date"
        row["result_label"] = "Mixed"
        return row

    t_idx = _session_index(ticker_df, earn_dt)
    if t_idx is None:
        row["status"] = "missing_ohlcv"
        row["result_label"] = "Mixed"
        return row

    def _anchor_prices(df: pd.DataFrame, idx: int) -> Dict[str, Optional[float]]:
        prices: Dict[str, Optional[float]] = {}
        for offset, key in (
            (30, "price_30d_before"),
            (20, "price_20d_before"),
            (10, "price_10d_before"),
            (5, "price_5d_before"),
        ):
            prices[key] = _price_at(df, idx - offset) if idx - offset >= 0 else None
        prices["price_on_earnings"] = _price_at(df, idx)
        for offset, key in ((1, "price_1d_after"), (5, "price_5d_after"), (10, "price_10d_after")):
            prices[key] = _price_at(df, idx + offset) if idx + offset < len(df) else None
        return prices

    t_prices = _anchor_prices(ticker_df, t_idx)
    row.update(t_prices)

    row["return_30d_pre"] = _window_return(ticker_df, t_idx - 30, t_idx) if t_idx >= 30 else None
    row["return_20d_pre"] = _window_return(ticker_df, t_idx - 20, t_idx) if t_idx >= 20 else None
    row["return_10d_pre"] = _window_return(ticker_df, t_idx - 10, t_idx) if t_idx >= 10 else None
    row["return_5d_pre"] = _window_return(ticker_df, t_idx - 5, t_idx) if t_idx >= 5 else None
    row["return_1d_post"] = _window_return(ticker_df, t_idx, t_idx + 1) if t_idx + 1 < len(ticker_df) else None
    row["return_5d_post"] = _window_return(ticker_df, t_idx, t_idx + 5) if t_idx + 5 < len(ticker_df) else None
    row["return_10d_post"] = _window_return(ticker_df, t_idx, t_idx + 10) if t_idx + 10 < len(ticker_df) else None

    spy_idx = _session_index(spy_df, earn_dt)
    qqq_idx = _session_index(qqq_df, earn_dt)
    if spy_idx is not None and spy_idx >= primary_window:
        spy_ret = _window_return(spy_df, spy_idx - primary_window, spy_idx)
        row["spy_relative_30d_pre"] = (
            round(row["return_30d_pre"] - spy_ret, 4)
            if row.get("return_30d_pre") is not None and spy_ret is not None
            else None
        )
    else:
        row["spy_relative_30d_pre"] = None

    if qqq_idx is not None and qqq_idx >= primary_window:
        qqq_ret = _window_return(qqq_df, qqq_idx - primary_window, qqq_idx)
        row["qqq_relative_30d_pre"] = (
            round(row["return_30d_pre"] - qqq_ret, 4)
            if row.get("return_30d_pre") is not None and qqq_ret is not None
            else None
        )
    else:
        row["qqq_relative_30d_pre"] = None

    vol_start = max(0, t_idx - primary_window)
    row.update(_volume_metrics(ticker_df, vol_start, t_idx - 1 if t_idx > 0 else t_idx))
    row.update(_compute_emas(ticker_df, t_idx))
    row.update(_ema_stack_metrics(ticker_df, t_idx))
    row["max_drawdown_30d_pre"] = _max_drawdown_pre(ticker_df, max(0, t_idx - primary_window), t_idx)

    if key_levels:
        supports = key_levels.get("support") or []
        resistances = key_levels.get("resistance") or []
        px = row.get("price_on_earnings")
        if px and supports:
            nearest_support = min(supports, key=lambda s: abs(float(s) - px))
            row["nearest_support"] = nearest_support
            row["support_distance_pct"] = round((px / float(nearest_support) - 1) * 100, 2)
        if px and resistances:
            nearest_res = min(resistances, key=lambda r: abs(float(r) - px))
            row["nearest_resistance"] = nearest_res
            row["resistance_distance_pct"] = round((float(nearest_res) / px - 1) * 100, 2)

    row["result_label"] = _label_pre_runup(row.get("return_30d_pre"))
    return row


def _summarize_events(events: List[Dict[str, Any]], *, primary_window: int = 30) -> Dict[str, Any]:
    usable = [e for e in events if e.get("status") == "ok" and e.get("return_30d_pre") is not None]
    n = len(usable)
    if n == 0:
        return {
            "events_analyzed": 0,
            "sample_limited": True,
            "pct_positive_30d_pre": None,
            "avg_30d_pre_return": None,
            "median_30d_pre_return": None,
            "pct_outperform_qqq": None,
            "pct_outperform_spy": None,
            "avg_1d_post_return": None,
            "avg_5d_post_return": None,
            "post_earnings_pattern": "missing",
            "volume_confirmation_rate": None,
        }

    pre30 = [float(e["return_30d_pre"]) for e in usable]
    qqq_rel = [float(e["qqq_relative_30d_pre"]) for e in usable if e.get("qqq_relative_30d_pre") is not None]
    spy_rel = [float(e["spy_relative_30d_pre"]) for e in usable if e.get("spy_relative_30d_pre") is not None]
    post1 = [float(e["return_1d_post"]) for e in usable if e.get("return_1d_post") is not None]
    post5 = [float(e["return_5d_post"]) for e in usable if e.get("return_5d_post") is not None]
    vol_flags = [e.get("volume_expansion") for e in usable if e.get("volume_expansion") is not None]

    avg_pre = round(float(np.mean(pre30)), 4)
    avg_post1 = round(float(np.mean(post1)), 4) if post1 else None
    avg_post5 = round(float(np.mean(post5)), 4) if post5 else None

    if avg_pre > 0 and avg_post1 is not None and avg_post1 < 0:
        post_pattern = "run-up then fade after earnings"
    elif avg_pre > 0 and avg_post5 is not None and avg_post5 > 0:
        post_pattern = "run-up tends to continue after earnings"
    elif avg_pre > 0:
        post_pattern = "pre-earnings run-up with mixed post-earnings follow-through"
    else:
        post_pattern = "no consistent pre-earnings run-up"

    return {
        "events_analyzed": n,
        "sample_limited": n < MIN_SAMPLE_EVENTS,
        "pct_positive_30d_pre": round(100.0 * sum(1 for x in pre30 if x > 0) / n, 2),
        "avg_30d_pre_return": avg_pre,
        "median_30d_pre_return": round(float(np.median(pre30)), 4),
        "pct_outperform_qqq": round(100.0 * sum(1 for x in qqq_rel if x > 0) / len(qqq_rel), 2) if qqq_rel else None,
        "pct_outperform_spy": round(100.0 * sum(1 for x in spy_rel if x > 0) / len(spy_rel), 2) if spy_rel else None,
        "avg_1d_post_return": avg_post1,
        "avg_5d_post_return": avg_post5,
        "post_earnings_pattern": post_pattern,
        "volume_confirmation_rate": round(100.0 * sum(1 for v in vol_flags if v) / len(vol_flags), 2) if vol_flags else None,
        "primary_window_trading_days": primary_window,
    }


def _evaluate_hypothesis(summary: Dict[str, Any], *, benchmark: str = "QQQ") -> Dict[str, Any]:
    n = int(summary.get("events_analyzed") or 0)
    if n < MIN_SAMPLE_EVENTS:
        return {
            "conclusion": "Insufficient sample",
            "detail": f"Only {n} usable earnings events — need at least {MIN_SAMPLE_EVENTS} for a stable read.",
            "benchmark": benchmark,
        }

    pct_pos = summary.get("pct_positive_30d_pre")
    avg_pre = summary.get("avg_30d_pre_return")
    rel_key = "qqq_relative_30d_pre" if benchmark.upper() == "QQQ" else "spy_relative_30d_pre"
    pct_out = summary.get("pct_outperform_qqq") if benchmark.upper() == "QQQ" else summary.get("pct_outperform_spy")
    post_pattern = str(summary.get("post_earnings_pattern") or "")

    ticker_specific = pct_out is not None and pct_out >= 55.0
    positive_pre = pct_pos is not None and pct_pos >= 55.0 and avg_pre is not None and avg_pre >= 3.0

    detail_parts = [
        f"{pct_pos}% of events had positive {summary.get('primary_window_trading_days', 30)}-day pre-earnings returns",
        f"average pre-earnings return {avg_pre}%",
    ]
    if pct_out is not None:
        detail_parts.append(f"{pct_out}% outperformed {benchmark} over the same window")
    if "fade" in post_pattern:
        detail_parts.append("pre-earnings gains often faded after the release")

    if positive_pre and ticker_specific:
        conclusion = "Hypothesis supported"
    elif positive_pre and not ticker_specific:
        conclusion = "Hypothesis partially supported"
        detail_parts.append(f"move magnitude may reflect broader {benchmark} strength rather than ticker-specific edge")
    else:
        conclusion = "Hypothesis not supported"

    return {
        "conclusion": conclusion,
        "detail": "; ".join(detail_parts) + ".",
        "benchmark": benchmark,
    }


def run_earnings_runup_study(
    ticker: str,
    *,
    benchmark: str = "QQQ",
    window: int = 30,
    key_levels: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run full earnings run-up study for one ticker."""
    sym = ticker.upper().strip()
    primary_window = int(window)
    events_raw, warnings = _merge_earnings_events(sym)

    ticker_df, ticker_src = _fetch_ohlcv(sym, period="max")
    spy_df, spy_src = _fetch_ohlcv("SPY", period="max")
    qqq_df, qqq_src = _fetch_ohlcv("QQQ", period="max")

    if ticker_df.empty:
        warnings.append("Missing ticker OHLCV — cannot compute returns.")

    analyzed: List[Dict[str, Any]] = []
    for ev in events_raw:
        analyzed.append(
            _analyze_event(
                ev,
                ticker_df,
                spy_df,
                qqq_df,
                primary_window=primary_window,
                key_levels=key_levels,
            )
        )

    summary = _summarize_events(analyzed, primary_window=primary_window)
    hypothesis = _evaluate_hypothesis(summary, benchmark=benchmark)

    from src.data.earnings_history.timing import build_earnings_timing_context

    timing = build_earnings_timing_context(sym, thesis_window_days=primary_window)

    payload: Dict[str, Any] = {
        "title": f"Earnings Run-Up Study — {sym}",
        "ticker": sym,
        "generated_at": datetime.now().replace(microsecond=0).isoformat(),
        "hypothesis": (
            f"{sym} tends to react positively around {primary_window} trading days before earnings."
        ),
        "benchmark": benchmark.upper(),
        "primary_window_trading_days": primary_window,
        "earnings_events_found": len(events_raw),
        "events": analyzed,
        "summary": summary,
        "hypothesis_evaluation": hypothesis,
        "earnings_timing": timing,
        "warnings": warnings,
        "data_sources": {
            "ticker_ohlcv": ticker_src,
            "spy_ohlcv": spy_src,
            "qqq_ohlcv": qqq_src,
            "earnings_dates": "alpha_vantage_reported_date+finnhub_calendar+yahoo_earnings_dates",
        },
        "research_only": True,
    }
    payload["report_paths"] = write_earnings_runup_reports(payload)
    return payload


def write_earnings_runup_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    sym = payload.get("ticker", "TICKER")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"earnings_runup_{sym}_{ts}"
    json_path = REPORTS / f"{base}.json"
    md_path = REPORTS / f"{base}.md"
    csv_path = REPORTS / f"{base}.csv"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_earnings_runup_markdown(payload), encoding="utf-8")
    _write_events_csv(payload.get("events") or [], csv_path)
    return {"json": str(json_path), "markdown": str(md_path), "csv": str(csv_path)}


def _write_events_csv(events: List[Dict[str, Any]], path: Path) -> None:
    if not events:
        path.write_text("", encoding="utf-8")
        return
    fieldnames: List[str] = []
    for ev in events:
        for k in ev:
            if k not in fieldnames:
                fieldnames.append(k)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for ev in events:
            writer.writerow(ev)


def format_earnings_runup_markdown(payload: Dict[str, Any]) -> str:
    sym = payload.get("ticker", "")
    summary = payload.get("summary") or {}
    hyp = payload.get("hypothesis_evaluation") or {}
    lines = [
        f"# Earnings Run-Up Study — {sym}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Hypothesis:** {payload.get('hypothesis')}",
        f"**Benchmark:** {payload.get('benchmark')}",
        "",
        "## Summary",
        "",
        f"- Events analyzed: {summary.get('events_analyzed', 0)}",
        f"- Sample limited: {'yes' if summary.get('sample_limited') else 'no'}",
        f"- % positive 30d pre-earnings: {summary.get('pct_positive_30d_pre', '—')}",
        f"- Average 30d pre-earnings return: {summary.get('avg_30d_pre_return', '—')}%",
        f"- Median 30d pre-earnings return: {summary.get('median_30d_pre_return', '—')}%",
        f"- % outperform QQQ: {summary.get('pct_outperform_qqq', '—')}",
        f"- % outperform SPY: {summary.get('pct_outperform_spy', '—')}",
        f"- Average +1d post-earnings: {summary.get('avg_1d_post_return', '—')}%",
        f"- Average +5d post-earnings: {summary.get('avg_5d_post_return', '—')}%",
        f"- Post-earnings pattern: {summary.get('post_earnings_pattern', '—')}",
        f"- Volume confirmation rate: {summary.get('volume_confirmation_rate', '—')}%",
        "",
    ]
    timing = payload.get("earnings_timing") or {}
    if timing.get("next_earnings_date"):
        lines.extend(
            [
                "## Upcoming earnings & timing",
                "",
                f"- **Next earnings:** {timing.get('next_earnings_date')} ({timing.get('report_timing')}) — "
                f"{timing.get('days_until_next_earnings')} days away",
                f"- **Thesis window:** {timing.get('thesis_window_start')} → {timing.get('thesis_window_end')} "
                f"({timing.get('thesis_window_trading_days')}d pre)",
                f"- **Phase:** {timing.get('timing_phase')} · in window: {timing.get('in_thesis_window')}",
                f"- **Timing note:** {timing.get('trade_timing_note')}",
                "",
            ]
        )
    lines.extend(
        [
            "## Conclusion",
            "",
            f"**{hyp.get('conclusion', '—')}** — {hyp.get('detail', '')}",
            "",
            "## Event Table",
            "",
            "| Earnings Date | 30d Pre | QQQ Rel | SPY Rel | 1d Post | 5d Post | Label |",
            "|---|---:|---:|---:|---:|---:|---|",
        ]
    )
    for ev in payload.get("events") or []:
        if ev.get("status") != "ok":
            continue
        lines.append(
            f"| {ev.get('earnings_date')} | {ev.get('return_30d_pre', '—')} | "
            f"{ev.get('qqq_relative_30d_pre', '—')} | {ev.get('spy_relative_30d_pre', '—')} | "
            f"{ev.get('return_1d_post', '—')} | {ev.get('return_5d_post', '—')} | "
            f"{ev.get('result_label', '—')} |"
        )
    if payload.get("warnings"):
        lines.extend(["", "## Warnings", ""])
        for w in payload["warnings"]:
            lines.append(f"- {w}")
    lines.extend(["", "*Research-only — not a trade recommendation.*", ""])
    return "\n".join(lines)


def format_earnings_runup_console(payload: Dict[str, Any]) -> str:
    summary = payload.get("summary") or {}
    hyp = payload.get("hypothesis_evaluation") or {}
    timing = payload.get("earnings_timing") or {}
    paths = payload.get("report_paths") or {}
    lines = [
        f"\n📊 Earnings Run-Up Study — {payload.get('ticker')}",
    ]
    if timing.get("next_earnings_date"):
        lines.extend(
            [
                f"   📅 Next earnings: {timing.get('next_earnings_date')} ({timing.get('report_timing')}) "
                f"· {timing.get('days_until_next_earnings')}d away · phase: {timing.get('timing_phase')}",
                f"   📅 Thesis window: {timing.get('thesis_window_start')} → {timing.get('thesis_window_end')}",
            ]
        )
    lines.extend(
        [
        f"   Events analyzed: {summary.get('events_analyzed', 0)} "
        f"(found {payload.get('earnings_events_found', 0)} release dates)",
        f"   Avg 30d pre-earnings return: {summary.get('avg_30d_pre_return', '—')}%",
        f"   % positive 30d pre: {summary.get('pct_positive_30d_pre', '—')}",
        f"   % outperform {payload.get('benchmark')}: "
        f"{summary.get('pct_outperform_qqq' if payload.get('benchmark') == 'QQQ' else 'pct_outperform_spy', '—')}",
        f"   Post-earnings pattern: {summary.get('post_earnings_pattern', '—')}",
        f"   Conclusion: {hyp.get('conclusion', '—')}",
        ]
    )
    if timing.get("trade_timing_note"):
        lines.append(f"   ⏱ Timing: {timing.get('trade_timing_note')}")
    if summary.get("sample_limited"):
        lines.append("   ⚠️  Sample limited — interpret with caution.")
    if paths:
        lines.append(f"   📄 MD: {paths.get('markdown')}")
        lines.append(f"   📄 JSON: {paths.get('json')}")
        lines.append(f"   📄 CSV: {paths.get('csv')}")
    return "\n".join(lines)


def _ema_stack_metrics(df: pd.DataFrame, session_idx: int) -> Dict[str, Any]:
    emas = _compute_emas(df, session_idx)
    e20, e50, e200 = emas.get("ema20"), emas.get("ema50"), emas.get("ema200")
    return {
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "ema20_above_ema50": e20 > e50 if e20 is not None and e50 is not None else None,
        "ema50_above_ema200": e50 > e200 if e50 is not None and e200 is not None else None,
    }


def _max_drawdown_pre(df: pd.DataFrame, start_idx: int, end_idx: int) -> Optional[float]:
    if df.empty or start_idx < 0 or end_idx >= len(df) or start_idx > end_idx:
        return None
    window = df.iloc[start_idx : end_idx + 1]["Close"].astype(float)
    if window.empty:
        return None
    peak = window.cummax()
    dd = (window / peak - 1.0) * 100.0
    return round(float(dd.min()), 4)


def _sample_quality_label(n: int) -> str:
    if n >= 12:
        return "Strong sample"
    if n >= MIN_SAMPLE_EVENTS:
        return "Limited sample"
    return "Too small"


def _prior_event(raw_events: List[Dict[str, Any]], earn_date: str) -> Optional[Dict[str, Any]]:
    prior = None
    for ev in sorted(raw_events, key=lambda x: x.get("earnings_date") or ""):
        if ev.get("earnings_date") == earn_date:
            return prior
        prior = ev
    return None


def _compute_event_conditions(
    event_row: Dict[str, Any],
    *,
    prior_raw: Optional[Dict[str, Any]],
    spy_df: pd.DataFrame,
    qqq_df: pd.DataFrame,
    vix_df: pd.DataFrame,
    smh_df: pd.DataFrame,
    earn_dt: date,
    primary_window: int = 30,
) -> Dict[str, Optional[bool]]:
    """Return condition flags; None means data missing — not scored."""
    cond: Dict[str, Optional[bool]] = {}

    cond["above_20_ema"] = event_row.get("above_20_ema")
    cond["above_50_ema"] = event_row.get("above_50_ema")
    cond["above_200_ema"] = event_row.get("above_200_ema")
    cond["ema20_above_ema50"] = event_row.get("ema20_above_ema50")
    cond["ema50_above_ema200"] = event_row.get("ema50_above_ema200")

    for days, key in ((10, "return_10d_positive"), (20, "return_20d_positive"), (30, "return_30d_positive")):
        ret_key = f"return_{days}d_pre"
        val = event_row.get(ret_key)
        cond[key] = val > 0 if val is not None else None

    rel = event_row.get("qqq_relative_30d_pre")
    cond["relative_strength_qqq_positive"] = rel > 0 if rel is not None else None

    vol_ratio = event_row.get("volume_vs_20d_avg")
    cond["volume_above_20d_avg"] = vol_ratio >= 1.0 if vol_ratio is not None else None
    vol_exp = event_row.get("volume_expansion")
    cond["volume_expansion"] = vol_exp if vol_exp is not None else None

    for bench_df, key in ((qqq_df, "qqq_positive_pre30"), (spy_df, "spy_positive_pre30"), (smh_df, "smh_positive_pre30")):
        b_idx = _session_index(bench_df, earn_dt)
        if b_idx is not None and b_idx >= primary_window:
            ret = _window_return(bench_df, b_idx - primary_window, b_idx)
            cond[key] = ret > 0 if ret is not None else None
        else:
            cond[key] = None

    vix_idx = _session_index(vix_df, earn_dt)
    if vix_idx is not None and not vix_df.empty:
        vix_close = _price_at(vix_df, vix_idx)
        cond["vix_below_threshold"] = vix_close < VIX_RISK_THRESHOLD if vix_close is not None else None
    else:
        cond["vix_below_threshold"] = None

    if prior_raw:
        eps_a = _safe_float(prior_raw.get("eps_actual"))
        eps_e = _safe_float(prior_raw.get("eps_estimate"))
        if eps_a is not None and eps_e is not None:
            cond["prior_quarter_beat"] = eps_a > eps_e
        else:
            cond["prior_quarter_beat"] = None
        surprise = _safe_float(prior_raw.get("eps_surprise_pct"))
        cond["prior_eps_surprise_positive"] = surprise > 0 if surprise is not None else None
    else:
        cond["prior_quarter_beat"] = None
        cond["prior_eps_surprise_positive"] = None

    close = event_row.get("price_on_earnings")
    ema50 = event_row.get("ema50")
    if close is not None and ema50 is not None and ema50 > 0:
        extension_pct = (close / ema50 - 1.0) * 100.0
        cond["not_extended_above_50ema"] = extension_pct <= EMA_EXTENSION_MAX_PCT
    else:
        cond["not_extended_above_50ema"] = None

    support_dist = event_row.get("support_distance_pct")
    if support_dist is not None:
        cond["invalidation_distance_reasonable"] = abs(float(support_dist)) <= SUPPORT_DISTANCE_MAX_PCT
    else:
        cond["invalidation_distance_reasonable"] = None

    return cond


def _summarize_condition_subset(
    rows: List[Dict[str, Any]],
    *,
    benchmark: str = "QQQ",
    primary_window: int = 30,
) -> Dict[str, Any]:
    usable = [r for r in rows if r.get("return_30d_pre") is not None]
    n = len(usable)
    if n == 0:
        return {
            "events": 0,
            "sample_quality": "Too small",
            "avg_30d_pre_return": None,
            "median_30d_pre_return": None,
            "pct_positive_30d_pre": None,
            "pct_outperform_benchmark": None,
            "avg_1d_post_return": None,
            "avg_5d_post_return": None,
            "continuation_rate": None,
            "avg_max_drawdown_30d_pre": None,
        }

    pre30 = [float(r["return_30d_pre"]) for r in usable]
    rel_key = "qqq_relative_30d_pre" if benchmark.upper() == "QQQ" else "spy_relative_30d_pre"
    rel = [float(r[rel_key]) for r in usable if r.get(rel_key) is not None]
    post1 = [float(r["return_1d_post"]) for r in usable if r.get("return_1d_post") is not None]
    post5 = [float(r["return_5d_post"]) for r in usable if r.get("return_5d_post") is not None]
    dd = [float(r["max_drawdown_30d_pre"]) for r in usable if r.get("max_drawdown_30d_pre") is not None]

    continuation = []
    for r in usable:
        if r.get("return_30d_pre") is not None and r.get("return_30d_pre") > 0 and r.get("return_5d_post") is not None:
            continuation.append(float(r["return_5d_post"]) > 0)
    cont_rate = round(100.0 * sum(continuation) / len(continuation), 2) if continuation else None

    return {
        "events": n,
        "sample_quality": _sample_quality_label(n),
        "avg_30d_pre_return": round(float(np.mean(pre30)), 4),
        "median_30d_pre_return": round(float(np.median(pre30)), 4),
        "pct_positive_30d_pre": round(100.0 * sum(1 for x in pre30 if x > 0) / n, 2),
        "pct_outperform_benchmark": round(100.0 * sum(1 for x in rel if x > 0) / len(rel), 2) if rel else None,
        "avg_1d_post_return": round(float(np.mean(post1)), 4) if post1 else None,
        "avg_5d_post_return": round(float(np.mean(post5)), 4) if post5 else None,
        "continuation_rate": cont_rate,
        "avg_max_drawdown_30d_pre": round(float(np.mean(dd)), 4) if dd else None,
        "primary_window_trading_days": primary_window,
    }


def _evaluate_single_condition(
    *,
    condition_key: str,
    condition_label: str,
    category: str,
    baseline: Dict[str, Any],
    when_true: Dict[str, Any],
    when_false: Dict[str, Any],
    benchmark: str,
) -> Dict[str, Any]:
    n_true = int(when_true.get("events") or 0)
    n_false = int(when_false.get("events") or 0)

    result: Dict[str, Any] = {
        "condition_key": condition_key,
        "condition_label": condition_label,
        "category": category,
        "baseline": baseline,
        "when_true": when_true,
        "when_false": when_false,
        "benchmark": benchmark,
    }

    if n_true < MIN_SAMPLE_EVENTS:
        result["edge_label"] = "Insufficient sample"
        result["detail"] = f"Only {n_true} events when condition true — need at least {MIN_SAMPLE_EVENTS}."
        result["interesting_but_insufficient"] = n_true >= 3
        return result

    b_avg = baseline.get("avg_30d_pre_return")
    t_avg = when_true.get("avg_30d_pre_return")
    b_pct = baseline.get("pct_positive_30d_pre")
    t_pct = when_true.get("pct_positive_30d_pre")
    b_out = baseline.get("pct_outperform_benchmark")
    t_out = when_true.get("pct_outperform_benchmark")

    avg_improved = (
        b_avg is not None and t_avg is not None and t_avg >= float(b_avg) + 2.0
    )
    pct_improved = (
        b_pct is not None and t_pct is not None and t_pct >= float(b_pct) + 5.0
    )
    out_improved = (
        b_out is not None and t_out is not None and t_out >= float(b_out) + 5.0 and t_out >= 55.0
    )

    detail_parts = [
        f"when true: avg 30d pre {t_avg}% vs baseline {b_avg}%",
        f"{t_pct}% positive vs baseline {b_pct}%",
    ]
    if t_out is not None:
        detail_parts.append(f"{t_out}% outperformed {benchmark} vs baseline {b_out}%")

    if avg_improved and pct_improved and out_improved:
        result["edge_label"] = "Conditional edge supported"
    elif avg_improved and (pct_improved or out_improved):
        result["edge_label"] = "Conditional edge partially supported"
        detail_parts.append("improvement may partly reflect broader benchmark strength")
    else:
        result["edge_label"] = "No conditional edge"

    result["detail"] = "; ".join(detail_parts) + "."
    result["interesting_but_insufficient"] = False
    return result


def run_earnings_runup_conditions_study(
    ticker: str,
    *,
    benchmark: str = "QQQ",
    window: int = 30,
    key_levels: Optional[Dict[str, Any]] = None,
    base_study: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """EARNINGS-RUNUP2 — conditional earnings edge analysis."""
    sym = ticker.upper().strip()
    primary_window = int(window)

    if base_study and base_study.get("ticker") == sym:
        analyzed = list(base_study.get("events") or [])
        baseline_summary = dict(base_study.get("summary") or {})
        runup1_conclusion = (base_study.get("hypothesis_evaluation") or {}).get("conclusion")
        warnings = list(base_study.get("warnings") or [])
        events_raw_count = base_study.get("earnings_events_found", len(analyzed))
    else:
        base = run_earnings_runup_study(sym, benchmark=benchmark, window=primary_window, key_levels=key_levels)
        analyzed = list(base.get("events") or [])
        baseline_summary = dict(base.get("summary") or {})
        runup1_conclusion = (base.get("hypothesis_evaluation") or {}).get("conclusion")
        warnings = list(base.get("warnings") or [])
        events_raw_count = base.get("earnings_events_found", len(analyzed))

    events_raw, merge_warnings = _merge_earnings_events(sym)
    warnings.extend(w for w in merge_warnings if w not in warnings)

    ticker_df, _ = _fetch_ohlcv(sym, period="max")
    spy_df, _ = _fetch_ohlcv("SPY", period="max")
    qqq_df, _ = _fetch_ohlcv("QQQ", period="max")
    vix_df, _ = _fetch_ohlcv("^VIX", period="max")
    smh_df, _ = _fetch_ohlcv("SMH", period="max")

    enriched: List[Dict[str, Any]] = []
    for row in analyzed:
        if row.get("status") != "ok":
            continue
        earn_dt = _to_date(row.get("earnings_date"))
        if earn_dt is None:
            continue
        prior = _prior_event(events_raw, row["earnings_date"])
        conditions = _compute_event_conditions(
            row,
            prior_raw=prior,
            spy_df=spy_df,
            qqq_df=qqq_df,
            vix_df=vix_df,
            smh_df=smh_df,
            earn_dt=earn_dt,
            primary_window=primary_window,
        )
        enriched.append({**row, "conditions": conditions})

    baseline = _summarize_condition_subset(enriched, benchmark=benchmark, primary_window=primary_window)
    baseline["pct_outperform_benchmark"] = (
        baseline_summary.get("pct_outperform_qqq")
        if benchmark.upper() == "QQQ"
        else baseline_summary.get("pct_outperform_spy")
    )

    condition_results: List[Dict[str, Any]] = []
    for defn in CONDITION_DEFINITIONS:
        key = defn["key"]
        true_rows = [r for r in enriched if r.get("conditions", {}).get(key) is True]
        false_rows = [r for r in enriched if r.get("conditions", {}).get(key) is False]
        when_true = _summarize_condition_subset(true_rows, benchmark=benchmark, primary_window=primary_window)
        when_false = _summarize_condition_subset(false_rows, benchmark=benchmark, primary_window=primary_window)
        condition_results.append(
            _evaluate_single_condition(
                condition_key=key,
                condition_label=defn["label"],
                category=defn["category"],
                baseline=baseline,
                when_true=when_true,
                when_false=when_false,
                benchmark=benchmark.upper(),
            )
        )

    supported = [c for c in condition_results if c.get("edge_label") == "Conditional edge supported"]
    partial = [c for c in condition_results if c.get("edge_label") == "Conditional edge partially supported"]
    weak = [c for c in condition_results if c.get("edge_label") == "No conditional edge"]
    insufficient = [c for c in condition_results if c.get("edge_label") == "Insufficient sample"]

    best = sorted(
        supported + partial,
        key=lambda c: (
            c.get("when_true", {}).get("avg_30d_pre_return") or -999,
            c.get("when_true", {}).get("pct_outperform_benchmark") or -999,
        ),
        reverse=True,
    )

    if supported:
        overall = "Conditional edge supported"
        overall_detail = (
            f"{len(supported)} condition(s) show ticker-specific improvement over baseline with usable sample."
        )
    elif partial:
        overall = "Conditional edge partially supported"
        overall_detail = (
            f"{len(partial)} condition(s) show mixed improvement — benchmark-relative edge not fully confirmed."
        )
    elif any(c.get("interesting_but_insufficient") for c in insufficient):
        overall = "Insufficient sample"
        overall_detail = "Some conditions look interesting but lack the minimum 6-event sample."
    else:
        overall = "No conditional edge"
        overall_detail = "No single condition produced a usable, benchmark-relative improvement over baseline."

    from src.data.earnings_history.timing import build_earnings_timing_context

    timing = build_earnings_timing_context(sym, thesis_window_days=primary_window)

    payload: Dict[str, Any] = {
        "title": f"Conditional Earnings Run-Up Study — {sym}",
        "ticker": sym,
        "generated_at": datetime.now().replace(microsecond=0).isoformat(),
        "benchmark": benchmark.upper(),
        "primary_window_trading_days": primary_window,
        "runup1_conclusion": runup1_conclusion,
        "runup1_conclusion_unchanged": True,
        "baseline": baseline,
        "events_with_conditions": enriched,
        "conditions": condition_results,
        "best_conditions": best[:5],
        "weak_conditions": sorted(
            weak,
            key=lambda c: c.get("when_true", {}).get("avg_30d_pre_return") or 999,
        )[:5],
        "insufficient_conditions": [c for c in insufficient if c.get("interesting_but_insufficient")][:5],
        "overall_evaluation": {
            "conclusion": overall,
            "detail": overall_detail,
            "supported_count": len(supported),
            "partial_count": len(partial),
            "no_edge_count": len(weak),
            "insufficient_count": len(insufficient),
        },
        "earnings_timing": timing,
        "earnings_events_found": events_raw_count,
        "warnings": warnings,
        "research_only": True,
    }
    payload["report_paths"] = write_earnings_runup_conditions_reports(payload)
    return payload


def write_earnings_runup_conditions_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    sym = payload.get("ticker", "TICKER")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"earnings_runup_conditions_{sym}_{ts}"
    json_path = REPORTS / f"{base}.json"
    md_path = REPORTS / f"{base}.md"
    csv_path = REPORTS / f"{base}.csv"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_earnings_runup_conditions_markdown(payload), encoding="utf-8")
    _write_conditions_csv(payload.get("conditions") or [], csv_path)
    return {"json": str(json_path), "markdown": str(md_path), "csv": str(csv_path)}


def _write_conditions_csv(conditions: List[Dict[str, Any]], path: Path) -> None:
    rows: List[Dict[str, Any]] = []
    for c in conditions:
        wt = c.get("when_true") or {}
        wf = c.get("when_false") or {}
        rows.append(
            {
                "condition_key": c.get("condition_key"),
                "condition_label": c.get("condition_label"),
                "category": c.get("category"),
                "edge_label": c.get("edge_label"),
                "events_true": wt.get("events"),
                "events_false": wf.get("events"),
                "sample_quality_true": wt.get("sample_quality"),
                "avg_30d_pre_true": wt.get("avg_30d_pre_return"),
                "pct_positive_true": wt.get("pct_positive_30d_pre"),
                "pct_outperform_benchmark_true": wt.get("pct_outperform_benchmark"),
                "avg_1d_post_true": wt.get("avg_1d_post_return"),
                "avg_5d_post_true": wt.get("avg_5d_post_return"),
                "continuation_rate_true": wt.get("continuation_rate"),
                "avg_30d_pre_false": wf.get("avg_30d_pre_return"),
                "detail": c.get("detail"),
            }
        )
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def format_earnings_runup_conditions_markdown(payload: Dict[str, Any]) -> str:
    sym = payload.get("ticker", "")
    baseline = payload.get("baseline") or {}
    overall = payload.get("overall_evaluation") or {}
    lines = [
        f"# Conditional Earnings Run-Up Study — {sym}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Benchmark:** {payload.get('benchmark')}",
        f"**EARNINGS-RUNUP1 conclusion (unchanged):** {payload.get('runup1_conclusion', '—')}",
        "",
        "## Baseline (all events)",
        "",
        f"- Events: {baseline.get('events', 0)}",
        f"- Avg 30d pre-return: {baseline.get('avg_30d_pre_return', '—')}%",
        f"- % positive: {baseline.get('pct_positive_30d_pre', '—')}",
        f"- % outperform benchmark: {baseline.get('pct_outperform_benchmark', '—')}",
        f"- Avg +1d / +5d post: {baseline.get('avg_1d_post_return', '—')}% / {baseline.get('avg_5d_post_return', '—')}%",
        "",
    ]
    timing = payload.get("earnings_timing") or {}
    if timing.get("next_earnings_date"):
        lines.extend(
            [
                "## Upcoming earnings & timing",
                "",
                f"- **Next earnings:** {timing.get('next_earnings_date')} ({timing.get('report_timing')}) — "
                f"{timing.get('days_until_next_earnings')} days away",
                f"- **Thesis window:** {timing.get('thesis_window_start')} → {timing.get('thesis_window_end')} "
                f"({timing.get('thesis_window_trading_days')}d pre)",
                f"- **Phase:** {timing.get('timing_phase')} · in window: {timing.get('in_thesis_window')}",
                f"- **Timing note:** {timing.get('trade_timing_note')}",
                "",
            ]
        )
        for ev in timing.get("future_events") or []:
            lines.append(
                f"- Future: {ev.get('earnings_date')} · {ev.get('fiscal_quarter') or '—'} · "
                f"{ev.get('actual_release_timing') or 'timing unknown'}"
            )
        lines.append("")
    lines.extend(
        [
            "## Overall conditional conclusion",
            "",
            f"**{overall.get('conclusion', '—')}** — {overall.get('detail', '')}",
            "",
            "## Condition results",
            "",
            "| Condition | True N | Avg 30d Pre | % Pos | % vs Bench | +1d | +5d | Edge |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for c in payload.get("conditions") or []:
        wt = c.get("when_true") or {}
        lines.append(
            f"| {c.get('condition_label')} | {wt.get('events', 0)} | "
            f"{wt.get('avg_30d_pre_return', '—')} | {wt.get('pct_positive_30d_pre', '—')} | "
            f"{wt.get('pct_outperform_benchmark', '—')} | {wt.get('avg_1d_post_return', '—')} | "
            f"{wt.get('avg_5d_post_return', '—')} | {c.get('edge_label', '—')} |"
        )
    if payload.get("best_conditions"):
        lines.extend(["", "## Best-performing conditions", ""])
        for c in payload["best_conditions"]:
            lines.append(f"- **{c.get('condition_label')}** — {c.get('edge_label')}: {c.get('detail', '')}")
    lines.extend(["", "*Research-only — not a trade recommendation.*", ""])
    return "\n".join(lines)


def format_earnings_runup_conditions_console(payload: Dict[str, Any]) -> str:
    baseline = payload.get("baseline") or {}
    overall = payload.get("overall_evaluation") or {}
    timing = payload.get("earnings_timing") or {}
    paths = payload.get("report_paths") or {}
    lines = [
        f"\n📊 Conditional Earnings Run-Up — {payload.get('ticker')}",
    ]
    if timing.get("next_earnings_date"):
        lines.extend(
            [
                f"   📅 Next earnings: {timing.get('next_earnings_date')} ({timing.get('report_timing')}) "
                f"· {timing.get('days_until_next_earnings')}d away · in window: {timing.get('in_thesis_window')}",
                f"   📅 Window: {timing.get('thesis_window_start')} → {timing.get('thesis_window_end')}",
            ]
        )
    lines.extend(
        [
        f"   RUNUP1 conclusion (unchanged): {payload.get('runup1_conclusion', '—')}",
        f"   Baseline events: {baseline.get('events', 0)} · avg 30d pre: {baseline.get('avg_30d_pre_return', '—')}%",
        f"   Overall: {overall.get('conclusion', '—')}",
        ]
    )
    if timing.get("trade_timing_note"):
        lines.append(f"   ⏱ Timing: {timing.get('trade_timing_note')}")
    for c in (payload.get("best_conditions") or [])[:3]:
        wt = c.get("when_true") or {}
        lines.append(
            f"   ✓ {c.get('condition_label')}: n={wt.get('events')} avg={wt.get('avg_30d_pre_return')}% "
            f"({c.get('edge_label')})"
        )
    if paths:
        lines.append(f"   📄 MD: {paths.get('markdown')}")
        lines.append(f"   📄 JSON: {paths.get('json')}")
        lines.append(f"   📄 CSV: {paths.get('csv')}")
    return "\n".join(lines)


def load_latest_earnings_runup_conditions_study(ticker: str) -> Optional[Dict[str, Any]]:
    sym = ticker.upper().strip()
    candidates = sorted(REPORTS.glob(f"earnings_runup_conditions_{sym}_*.json"), reverse=True)
    for path in candidates:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    return None


def load_latest_earnings_runup_study(ticker: str) -> Optional[Dict[str, Any]]:
    sym = ticker.upper().strip()
    candidates = sorted(REPORTS.glob(f"earnings_runup_{sym}_*.json"), reverse=True)
    for path in candidates:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    return None
