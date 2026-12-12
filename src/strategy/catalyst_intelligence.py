"""
Phase I — Earnings + catalyst intelligence (why did the stock move?).

Research-only. Uses Yahoo/Finnhub when available; never guesses missing catalyst data.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from configs.catalyst_intelligence import (
    CATALYST_OPPORTUNITY_ADJUST,
    CATALYST_WATCHLIST_BONUS,
    EARNINGS_RECENCY_DAYS,
    VOLUME_SPIKE_RATIO,
)
from src.strategy.company_evaluation import is_etf_instrument

logger = logging.getLogger(__name__)

_earnings_cache: Dict[str, Dict[str, Any]] = {}
_ohlcv_cache: Dict[str, pd.DataFrame] = {}


def clear_catalyst_cache() -> None:
    _earnings_cache.clear()
    _ohlcv_cache.clear()


def enrich_catalyst_intelligence(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach Phase I catalyst fields to a scan record."""
    ticker = str(record.get("ticker") or "").upper()
    if not ticker:
        return _missing_catalyst(record, "No ticker")

    if is_etf_instrument(ticker, record):
        return _etf_catalyst(record)

    earnings_ctx = fetch_earnings_context(ticker)
    if not earnings_ctx.get("last_earnings_date") and record.get("last_earnings_date"):
        earnings_ctx["last_earnings_date"] = record["last_earnings_date"]
        earnings_ctx["available"] = True
    if not earnings_ctx.get("next_earnings_date") and record.get("next_earnings_date"):
        earnings_ctx["next_earnings_date"] = record["next_earnings_date"]
        earnings_ctx["available"] = True
    if earnings_ctx.get("available") and not earnings_ctx.get("source"):
        earnings_ctx["source"] = "tv_equivalent"
    ohlcv = _fetch_ohlcv(ticker)
    reaction = _earnings_reaction_metrics(ticker, earnings_ctx, ohlcv)

    volume_spike, vol_ratio = _detect_volume_spike(record, ohlcv)
    sector_aligned = _detect_sector_alignment(record)
    news_active = _news_feed_active(record)
    technical_breakout = _detect_technical_breakout(record)

    earnings_reaction_label = reaction.get("earnings_reaction_label") or "Missing Data"
    catalyst_type, move_quality, warnings = _classify_catalyst(
        record=record,
        earnings_ctx=earnings_ctx,
        reaction=reaction,
        volume_spike=volume_spike,
        vol_ratio=vol_ratio,
        sector_aligned=sector_aligned,
        news_active=news_active,
        technical_breakout=technical_breakout,
    )

    catalyst_score = _compute_catalyst_score(
        catalyst_type=catalyst_type,
        move_quality=move_quality,
        earnings_reaction_label=earnings_reaction_label,
        volume_spike=volume_spike,
        sector_aligned=sector_aligned,
    )

    summary = _build_catalyst_summary(
        ticker=ticker,
        catalyst_type=catalyst_type,
        move_quality=move_quality,
        earnings_reaction_label=earnings_reaction_label,
        reaction=reaction,
        volume_spike=volume_spike,
        sector_aligned=sector_aligned,
    )

    updates = {
        "last_earnings_date": earnings_ctx.get("last_earnings_date") or record.get("last_earnings_date"),
        "next_earnings_date": earnings_ctx.get("next_earnings_date") or record.get("next_earnings_date"),
        "earnings_move_direction": reaction.get("earnings_move_direction"),
        "price_change_after_earnings": reaction.get("price_change_after_earnings"),
        "volume_change_after_earnings": reaction.get("volume_change_after_earnings"),
        "gap_after_earnings": reaction.get("gap_after_earnings"),
        "earnings_reaction_label": earnings_reaction_label,
        "catalyst_type": catalyst_type,
        "move_quality": move_quality,
        "catalyst_warnings": warnings,
        "catalyst_score": catalyst_score,
        "catalyst_summary": summary,
        "catalyst_volume_spike_ratio": vol_ratio,
        "sector_aligned": sector_aligned,
        "catalyst_earnings_source": earnings_ctx.get("source"),
    }
    updates.update(_finnhub_eps_context(ticker))
    _merge_earnings_data_sources(record, updates, earnings_ctx)
    return updates


def _finnhub_eps_context(ticker: str) -> Dict[str, Any]:
    """Latest Finnhub EPS surprise for catalyst/earnings quality."""
    try:
        from src.config.settings import FINNHUB_API_KEY
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        if not (FINNHUB_API_KEY or "").strip():
            return {
                "finnhub_eps_available": False,
                "eps_surprise_pct": None,
                "last_eps_actual": None,
                "last_eps_estimate": None,
                "eps_surprise_label": "Missing Data",
            }

        df = FinnhubDataFetcher().get_eps_surprise(ticker)
        if df is None or df.empty:
            return {
                "finnhub_eps_available": False,
                "eps_surprise_pct": None,
                "last_eps_actual": None,
                "last_eps_estimate": None,
                "eps_surprise_label": "Missing Data",
            }

        row = df.iloc[0]
        surprise = row.get("surprise_pct")
        actual = row.get("actual")
        estimate = row.get("estimate")
        label = "No Clear Reaction"
        if surprise is not None:
            try:
                sp = float(surprise)
                if sp >= 5:
                    label = "Strong Positive Surprise"
                elif sp >= 1:
                    label = "Weak Positive Surprise"
                elif sp <= -5:
                    label = "Negative Surprise"
                elif sp < 0:
                    label = "Slight Miss"
            except (TypeError, ValueError):
                pass

        return {
            "finnhub_eps_available": True,
            "eps_surprise_pct": surprise,
            "last_eps_actual": actual,
            "last_eps_estimate": estimate,
            "eps_surprise_label": label,
            "eps_report_period": row.get("period"),
        }
    except Exception as exc:
        logger.debug("Finnhub EPS context failed for %s: %s", ticker, exc)
        return {
            "finnhub_eps_available": False,
            "eps_surprise_pct": None,
            "eps_surprise_label": "Missing Data",
        }


def catalyst_watchlist_bonus(record: Dict[str, Any]) -> float:
    label = record.get("move_quality") or "Unknown"
    return float(CATALYST_WATCHLIST_BONUS.get(label, 0.0))


def catalyst_opportunity_adjust(record: Dict[str, Any]) -> float:
    label = record.get("move_quality") or "Unknown"
    return float(CATALYST_OPPORTUNITY_ADJUST.get(label, 0.0))


def fetch_earnings_context(ticker: str) -> Dict[str, Any]:
    symbol = ticker.upper().strip()
    if symbol in _earnings_cache:
        return _earnings_cache[symbol]

    ctx: Dict[str, Any] = {
        "ticker": symbol,
        "available": False,
        "source": "missing",
        "last_earnings_date": None,
        "next_earnings_date": None,
    }

    finnhub_dates = _finnhub_earnings_dates(symbol)
    yahoo_dates = _yahoo_earnings_dates(symbol)
    dates = finnhub_dates or yahoo_dates

    if dates:
        today = datetime.now().date()
        past = sorted([d for d in dates if d <= today], reverse=True)
        future = sorted([d for d in dates if d > today])
        ctx["available"] = True
        ctx["source"] = "finnhub" if finnhub_dates else "yahoo"
        ctx["last_earnings_date"] = past[0].isoformat() if past else None
        ctx["next_earnings_date"] = future[0].isoformat() if future else None
    else:
        try:
            from src.data.datafill.enrichment_bridge import tv_earnings_context_from_cache

            tv_ctx = tv_earnings_context_from_cache(symbol)
            if tv_ctx.get("available"):
                ctx.update(tv_ctx)
        except Exception:
            pass

    if not ctx.get("last_earnings_date") or not ctx.get("next_earnings_date"):
        try:
            from src.data.earnings_history.queries import earnings_context_from_history

            hist = earnings_context_from_history(symbol)
            if hist.get("available"):
                ctx["last_earnings_date"] = ctx.get("last_earnings_date") or hist.get("last_earnings_date")
                ctx["next_earnings_date"] = ctx.get("next_earnings_date") or hist.get("next_earnings_date")
                ctx["available"] = True
                if ctx.get("source") == "missing":
                    ctx["source"] = "earnings_history_cache"
        except Exception:
            pass

    if not ctx.get("last_earnings_date"):
        reported = _finnhub_reported_earnings_dates(symbol)
        if reported:
            ctx["last_earnings_date"] = reported[0].isoformat()
            ctx["available"] = True
            if ctx.get("source") == "missing":
                ctx["source"] = "finnhub_reported"

    if not ctx.get("last_earnings_date"):
        eps_ctx = _finnhub_eps_context(symbol)
        est = _fiscal_period_to_estimated_report_date(str(eps_ctx.get("eps_report_period") or ""))
        if est:
            ctx["last_earnings_date"] = est
            ctx["available"] = True
            if ctx.get("source") == "missing":
                ctx["source"] = "finnhub_eps_period"

    if not ctx.get("last_earnings_date"):
        try:
            sec_path = Path(__file__).resolve().parents[2] / "data" / "cache" / "sec" / f"{symbol}_sec_summary.json"
            if sec_path.exists():
                import json

                sec = json.loads(sec_path.read_text(encoding="utf-8"))
                sec_date = sec.get("latest_8k_date") or sec.get("latest_10q_date")
                if sec_date:
                    ctx["last_earnings_date"] = str(sec_date)[:10]
                    ctx["available"] = True
                    if ctx.get("source") == "missing":
                        ctx["source"] = "sec_edgar"
        except Exception:
            pass

    _earnings_cache[symbol] = ctx
    return ctx


def _finnhub_reported_earnings_dates(symbol: str) -> List[datetime.date]:
    """Past Finnhub calendar rows with reported EPS (actual announcement dates)."""
    try:
        from src.config.settings import FINNHUB_API_KEY
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        if not (FINNHUB_API_KEY or "").strip():
            return []
        fh = FinnhubDataFetcher()
        start = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
        end = datetime.now().strftime("%Y-%m-%d")
        rows = fh.get_earnings_calendar(symbol, start, end)
        today = datetime.now().date()
        dates: List[datetime.date] = []
        for row in rows:
            raw = row.get("date")
            if not raw:
                continue
            d = _to_date(raw)
            if d is None or d > today:
                continue
            if row.get("epsActual") is not None or row.get("revenueActual") is not None:
                dates.append(d)
            elif d <= today:
                dates.append(d)
        return sorted(set(dates), reverse=True)
    except Exception as exc:
        logger.debug("Finnhub reported earnings dates failed for %s: %s", symbol, exc)
        return []


def _fiscal_period_to_estimated_report_date(period: str) -> Optional[str]:
    """Estimate earnings report date from fiscal quarter-end (typical ~5 week lag)."""
    if not str(period or "").strip():
        return None
    end = _to_date(period)
    if end is None:
        return None
    est = end + timedelta(days=32)
    if est > datetime.now().date():
        return None
    return est.isoformat()


def refresh_earnings_reaction_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute earnings reaction after Earnings Intelligence backfills last_earnings_date."""
    ticker = str(record.get("ticker") or "").upper()
    if not ticker or is_etf_instrument(ticker, record):
        return {}

    last = record.get("last_earnings_date") or record.get("quartr_earnings_date")
    if not last:
        return {}

    prior_label = record.get("earnings_reaction_label")
    if prior_label and prior_label not in ("Missing Data", "Unknown"):
        return {}

    earnings_ctx = {
        "last_earnings_date": last,
        "next_earnings_date": record.get("next_earnings_date"),
        "available": True,
    }
    reaction = _earnings_reaction_metrics(ticker, earnings_ctx, _fetch_ohlcv(ticker))
    label = reaction.get("earnings_reaction_label")
    if not label or label == "Missing Data":
        return {}
    return {
        "last_earnings_date": last,
        **reaction,
    }


def _etf_catalyst(record: Dict[str, Any]) -> Dict[str, Any]:
    volume_spike, vol_ratio = _detect_volume_spike(record, _fetch_ohlcv(str(record.get("ticker", ""))))
    sector_aligned = _detect_sector_alignment(record)
    macro = str(record.get("macro_context") or "").lower()

    if volume_spike and sector_aligned:
        catalyst_type = "sector momentum"
        move_quality = "Sector-Driven Move"
    elif volume_spike:
        catalyst_type = "unusual volume"
        move_quality = "Momentum Move"
    elif macro in ("risk_on", "risk_off", "bullish", "bearish"):
        catalyst_type = "macro move"
        move_quality = "Sector-Driven Move"
    else:
        catalyst_type = "unknown"
        move_quality = "Unknown"

    warnings = ["ETF — earnings catalyst N/A; evaluate sector/macro/volume context"]
    summary = (
        f"ETF move context: {catalyst_type.replace('_', ' ')} — "
        f"{'sector-aligned' if sector_aligned else 'sector context unclear'}"
    )

    updates = {
        "last_earnings_date": None,
        "next_earnings_date": None,
        "earnings_move_direction": None,
        "price_change_after_earnings": None,
        "volume_change_after_earnings": None,
        "gap_after_earnings": None,
        "earnings_reaction_label": "Missing Data",
        "catalyst_type": catalyst_type,
        "move_quality": move_quality,
        "catalyst_warnings": warnings,
        "catalyst_score": _compute_catalyst_score(
            catalyst_type, move_quality, "Missing Data", volume_spike, sector_aligned
        ),
        "catalyst_summary": summary,
        "catalyst_volume_spike_ratio": vol_ratio,
        "sector_aligned": sector_aligned,
        "catalyst_earnings_source": "etf_not_applicable",
    }
    _merge_earnings_data_sources(record, updates, {"available": False, "source": "etf_not_applicable"})
    return updates


def _missing_catalyst(record: Dict[str, Any], reason: str) -> Dict[str, Any]:
    updates = {
        "last_earnings_date": None,
        "next_earnings_date": None,
        "earnings_move_direction": None,
        "price_change_after_earnings": None,
        "volume_change_after_earnings": None,
        "gap_after_earnings": None,
        "earnings_reaction_label": "Missing Data",
        "catalyst_type": "unknown",
        "move_quality": "Unknown",
        "catalyst_warnings": [reason],
        "catalyst_score": None,
        "catalyst_summary": "Catalyst data unavailable — treat move as unconfirmed",
        "sector_aligned": False,
        "catalyst_earnings_source": "missing",
    }
    _merge_earnings_data_sources(record, updates, {"available": False, "source": "missing"})
    return updates


def _yahoo_earnings_dates(symbol: str) -> List[datetime.date]:
    dates: List[datetime.date] = []
    try:
        import yfinance as yf

        ticker = yf.Ticker(symbol)
        ed = getattr(ticker, "earnings_dates", None)
        if ed is None or (hasattr(ed, "empty") and ed.empty):
            cal = getattr(ticker, "calendar", None)
            if isinstance(cal, dict) and cal.get("Earnings Date"):
                raw = cal["Earnings Date"]
                if isinstance(raw, list):
                    for item in raw:
                        dates.append(_to_date(item))
                else:
                    dates.append(_to_date(raw))
        else:
            for idx in ed.index:
                dates.append(_to_date(idx))
    except Exception as exc:
        logger.debug("Yahoo earnings dates failed for %s: %s", symbol, exc)
    return [d for d in dates if d is not None]


def _finnhub_earnings_dates(symbol: str) -> List[datetime.date]:
    try:
        from src.config.settings import FINNHUB_API_KEY
        from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher

        if not (FINNHUB_API_KEY or "").strip():
            return []
        fh = FinnhubDataFetcher()
        start = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
        end = (datetime.now() + timedelta(days=120)).strftime("%Y-%m-%d")
        rows = fh.get_earnings_calendar(symbol, start, end)
        dates = []
        for row in rows:
            d = _to_date(row.get("date"))
            if d:
                dates.append(d)
        return dates
    except Exception as exc:
        logger.debug("Finnhub earnings failed for %s: %s", symbol, exc)
        return []


def _fetch_ohlcv(ticker: str) -> pd.DataFrame:
    symbol = ticker.upper().strip()
    if symbol in _ohlcv_cache:
        return _ohlcv_cache[symbol]
    df = pd.DataFrame()
    try:
        from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

        df = YahooDataFetcher(cache_ttl=300).get_data(symbol, "6mo", "1d")
    except Exception as exc:
        logger.debug("OHLCV fetch failed for catalyst %s: %s", symbol, exc)
    _ohlcv_cache[symbol] = df
    return df


def _earnings_reaction_metrics(
    ticker: str,
    earnings_ctx: Dict[str, Any],
    ohlcv: pd.DataFrame,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "earnings_reaction_label": "Missing Data",
        "earnings_move_direction": None,
        "price_change_after_earnings": None,
        "volume_change_after_earnings": None,
        "gap_after_earnings": None,
    }
    last = earnings_ctx.get("last_earnings_date")
    if not last or ohlcv is None or ohlcv.empty:
        return result

    earn_dt = _to_date(last)
    if earn_dt is None:
        return result

    if (datetime.now().date() - earn_dt).days > 45:
        result["earnings_reaction_label"] = "No Clear Reaction"
        return result

    idx = ohlcv.index
    norm_idx = pd.to_datetime(idx).tz_localize(None) if getattr(idx, "tz", None) else pd.to_datetime(idx)
    ohlcv = ohlcv.copy()
    ohlcv.index = norm_idx

    dates = pd.to_datetime(ohlcv.index).date
    on_or_after = ohlcv[[d >= earn_dt for d in dates]]
    if on_or_after.empty:
        return result

    event_pos = ohlcv.index.get_indexer([on_or_after.index[0]], method="nearest")[0]
    if event_pos <= 0:
        return result

    pre = ohlcv.iloc[event_pos - 1]
    event_bar = ohlcv.iloc[event_pos]
    post_bar = ohlcv.iloc[min(event_pos + 4, len(ohlcv) - 1)]

    pre_close = float(pre["Close"])
    event_close = float(event_bar["Close"])
    post_close = float(post_bar["Close"])
    if pre_close <= 0:
        return result

    pct_1d = round((event_close - pre_close) / pre_close * 100, 2)
    pct_5d = round((post_close - pre_close) / pre_close * 100, 2)
    result["price_change_after_earnings"] = pct_5d

    event_open = float(event_bar.get("Open", event_close))
    result["gap_after_earnings"] = round((event_open - pre_close) / pre_close * 100, 2)

    lookback = ohlcv.iloc[max(0, event_pos - 20):event_pos]
    avg_vol = float(lookback["Volume"].mean()) if not lookback.empty else 0.0
    event_vol = float(event_bar.get("Volume", 0))
    if avg_vol > 0:
        result["volume_change_after_earnings"] = round((event_vol / avg_vol - 1) * 100, 2)

    if pct_5d > 1.0:
        result["earnings_move_direction"] = "up"
    elif pct_5d < -1.0:
        result["earnings_move_direction"] = "down"
    else:
        result["earnings_move_direction"] = "flat"

    result["earnings_reaction_label"] = _label_earnings_reaction(pct_1d, pct_5d, result.get("volume_change_after_earnings"))
    return result


def _label_earnings_reaction(pct_1d: float, pct_5d: float, vol_chg: Optional[float]) -> str:
    if pct_5d >= 4.0 and (vol_chg is None or vol_chg >= 15):
        return "Strong Positive Reaction"
    if pct_5d >= 1.5:
        return "Weak Positive Reaction"
    if pct_5d <= -2.5:
        return "Negative Reaction"
    if pct_1d >= 2.0 and pct_5d < pct_1d * 0.4:
        return "Faded Earnings Move"
    if abs(pct_5d) < 1.0:
        return "No Clear Reaction"
    return "No Clear Reaction"


def _detect_volume_spike(record: Dict[str, Any], ohlcv: pd.DataFrame) -> Tuple[bool, Optional[float]]:
    tf = record.get("technical_features") or {}
    if str(tf.get("volume_regime")) == "high":
        return True, None

    if ohlcv is None or len(ohlcv) < 22:
        return False, None
    recent = float(ohlcv["Volume"].iloc[-1])
    avg = float(ohlcv["Volume"].iloc[-21:-1].mean())
    if avg <= 0:
        return False, None
    ratio = round(recent / avg, 2)
    return ratio >= VOLUME_SPIKE_RATIO, ratio


def _detect_sector_alignment(record: Dict[str, Any]) -> bool:
    bias = str(record.get("trade_bias") or "neutral").lower()
    macro = str(record.get("macro_context") or "neutral").lower()
    trend = str(record.get("primary_trend") or "").lower()

    if bias == "long" and macro in ("risk_on", "bullish") and "bull" in trend:
        return True
    if bias == "short" and macro in ("risk_off", "bearish") and "bear" in trend:
        return True
    if bias == "long" and "bull" in trend and macro == "neutral":
        return True
    return False


def _news_feed_active(record: Dict[str, Any]) -> bool:
    sources = record.get("data_sources") or {}
    return str(sources.get("news", "")).lower() == "available"


def _detect_technical_breakout(record: Dict[str, Any]) -> bool:
    patterns = record.get("patterns") or []
    breakout_tokens = ("breakout", "triangle", "flag", "wedge", "reversal")
    for name in patterns:
        lower = str(name).lower()
        if any(tok in lower for tok in breakout_tokens):
            return True
    style = str(record.get("setup_style_category") or "").lower()
    return "continuation" in style or "breakout" in style


def _classify_catalyst(
    *,
    record: Dict[str, Any],
    earnings_ctx: Dict[str, Any],
    reaction: Dict[str, Any],
    volume_spike: bool,
    vol_ratio: Optional[float],
    sector_aligned: bool,
    news_active: bool,
    technical_breakout: bool,
) -> Tuple[str, str, List[str]]:
    warnings: List[str] = []
    last = earnings_ctx.get("last_earnings_date")
    earnings_recent = False
    if last:
        earn_dt = _to_date(last)
        if earn_dt and (datetime.now().date() - earn_dt).days <= EARNINGS_RECENCY_DAYS:
            earnings_recent = True

    reaction_label = reaction.get("earnings_reaction_label") or "Missing Data"

    if earnings_recent and reaction_label != "Missing Data":
        catalyst_type = "earnings"
        if reaction_label in ("Strong Positive Reaction", "Weak Positive Reaction", "Negative Reaction"):
            company = record.get("company_evaluation_label")
            if company in ("Strong Foundation", "Good Speculative"):
                move_quality = "Fundamental Move"
            else:
                move_quality = "Momentum Move" if volume_spike else "Weak / Unconfirmed Move"
        elif reaction_label == "Faded Earnings Move":
            move_quality = "Weak / Unconfirmed Move"
            warnings.append("Earnings move faded — hype risk elevated")
        else:
            move_quality = "Weak / Unconfirmed Move"
        return catalyst_type, move_quality, warnings

    if volume_spike and sector_aligned:
        return "sector momentum", "Sector-Driven Move", warnings

    if volume_spike:
        warnings.append(
            f"Unusual volume detected"
            + (f" ({vol_ratio}x 20d avg)" if vol_ratio else "")
            + " — confirm catalyst before sizing"
        )
        return "unusual volume", "Momentum Move", warnings

    if sector_aligned:
        return "sector momentum", "Sector-Driven Move", warnings

    macro = str(record.get("macro_context") or "").lower()
    if macro in ("risk_on", "risk_off", "bullish", "bearish"):
        return "macro move", "Sector-Driven Move", warnings

    if news_active and (volume_spike or technical_breakout):
        warnings.append("News feed active — magnitude not fully scored in v1")
        return "news hype", "Hype / News Move", warnings

    if technical_breakout:
        return "technical breakout", "Technical Breakout Only", warnings

    warnings.append("No clear catalyst identified — treat as technical/unconfirmed")
    return "unknown", "Unknown", warnings


def _compute_catalyst_score(
    catalyst_type: str,
    move_quality: str,
    earnings_reaction_label: str,
    volume_spike: bool,
    sector_aligned: bool,
) -> float:
    score = 40.0
    quality_points = {
        "Fundamental Move": 28.0,
        "Sector-Driven Move": 20.0,
        "Momentum Move": 15.0,
        "Hype / News Move": 8.0,
        "Technical Breakout Only": 10.0,
        "Weak / Unconfirmed Move": -10.0,
        "Unknown": 0.0,
    }
    score += quality_points.get(move_quality, 0.0)

    if catalyst_type == "earnings":
        score += 12.0
    elif catalyst_type in ("sector momentum", "unusual volume"):
        score += 8.0
    elif catalyst_type == "unknown":
        score -= 8.0

    if earnings_reaction_label == "Strong Positive Reaction":
        score += 10.0
    elif earnings_reaction_label == "Negative Reaction":
        score -= 8.0

    if volume_spike:
        score += 5.0
    if sector_aligned:
        score += 5.0

    return round(max(0.0, min(score, 100.0)), 2)


def _build_catalyst_summary(
    *,
    ticker: str,
    catalyst_type: str,
    move_quality: str,
    earnings_reaction_label: str,
    reaction: Dict[str, Any],
    volume_spike: bool,
    sector_aligned: bool,
) -> str:
    parts = [f"{ticker}: likely {catalyst_type.replace('_', ' ')} — {move_quality}"]
    if earnings_reaction_label != "Missing Data":
        pct = reaction.get("price_change_after_earnings")
        if pct is not None:
            parts.append(f"earnings reaction {earnings_reaction_label} ({pct:+.1f}% post-event)")
        else:
            parts.append(f"earnings reaction {earnings_reaction_label}")
    if volume_spike:
        parts.append("volume elevated")
    if sector_aligned:
        parts.append("sector/market aligned")
    if catalyst_type == "unknown":
        parts.append("driver unconfirmed")
    return ". ".join(parts) + "."


def _merge_earnings_data_sources(
    record: Dict[str, Any],
    updates: Dict[str, Any],
    earnings_ctx: Dict[str, Any],
) -> None:
    sources = dict(record.get("data_sources") or {})
    src = earnings_ctx.get("source") or "missing"
    if src == "etf_not_applicable":
        sources["earnings"] = "etf_not_applicable"
    elif earnings_ctx.get("available"):
        sources["earnings"] = src
    else:
        sources["earnings"] = "missing"
    updates["data_sources"] = sources
    integrations = dict(record.get("data_integrations") or {})
    integrations["earnings"] = sources["earnings"]
    updates["data_integrations"] = integrations


def _to_date(value: Any) -> Optional[datetime.date]:
    if value is None:
        return None
    try:
        if hasattr(value, "date"):
            return value.date()
        return pd.to_datetime(value).date()
    except Exception:
        return None


def format_catalyst_console_line(record: Dict[str, Any]) -> str:
    ctype = record.get("catalyst_type", "unknown")
    quality = record.get("move_quality", "Unknown")
    score = record.get("catalyst_score")
    score_txt = f"{score:.0f}" if score is not None else "N/A"
    summary = record.get("catalyst_summary", "")
    short = summary[:90] + "…" if len(summary) > 90 else summary
    ticker = record.get("ticker") or "?"
    return f"      {ticker} | Catalyst: {ctype} | {quality} ({score_txt}) — {short}"
