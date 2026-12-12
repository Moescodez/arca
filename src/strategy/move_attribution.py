"""
Phase K — Move attribution engine (why is price moving?).

Research-only. Combines OHLCV, Phase I catalyst context, Phase J Quartr notes, and
sector/macro alignment. Never guesses missing inputs.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from configs.move_attribution import (
    EARNINGS_EVENT_DAYS,
    MOVE_DRIVER_LABELS,
    MOVE_LEG_MIN_PCT,
    MOVE_LOOKBACK_DAYS,
    VOLUME_CHANGE_MIN_PCT,
    VOLUME_CONFIRM_RATIO,
    VOLUME_CONFIRMATION_LABELS,
)
from src.strategy.company_evaluation import is_etf_instrument

logger = logging.getLogger(__name__)


def enrich_move_attribution(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach Phase K move attribution fields to a scan record."""
    ticker = str(record.get("ticker") or "").upper()
    if not ticker:
        return _missing_move_attribution(record, "No ticker")

    if is_etf_instrument(ticker, record):
        return _attribute_etf_move(record)

    ohlcv = _fetch_ohlcv(ticker)
    swing = _detect_move_swing(record, ohlcv)
    vol_info = _volume_context(record, ohlcv, swing)
    earn_event = _related_earnings_event(record)
    news_event = _related_news_event(record)
    sector_aligned = _sector_aligned_bool(record)
    market_aligned = _market_aligned_bool(record)
    driver, driver_signals = _classify_move_driver(
        record=record,
        swing=swing,
        vol_info=vol_info,
        earn_event=earn_event,
        news_event=news_event,
        sector_aligned=sector_aligned,
        market_aligned=market_aligned,
    )
    summary = _build_move_attribution_summary(
        ticker=ticker,
        swing=swing,
        vol_info=vol_info,
        earn_event=earn_event,
        news_event=news_event,
        sector_aligned=sector_aligned,
        market_aligned=market_aligned,
        driver=driver,
    )

    integrations = dict(record.get("data_integrations") or {})
    integrations["move_attribution"] = "available" if swing.get("available") else "partial"
    if not swing.get("available") and not _has_context_signals(record):
        integrations["move_attribution"] = "missing"

    return {
        "move_start_date": swing.get("move_start_date"),
        "move_start_price": swing.get("move_start_price"),
        "move_pct_since_start": swing.get("move_pct_since_start"),
        "volume_confirmation": vol_info.get("volume_confirmation"),
        "volume_change_since_move_pct": vol_info.get("volume_change_since_move_pct"),
        "related_earnings_event": earn_event,
        "related_news_event": news_event,
        "sector_aligned": sector_aligned,
        "market_aligned": market_aligned,
        "likely_move_driver": driver,
        "move_driver_signals": driver_signals,
        "move_attribution_summary": summary,
        "data_integrations": integrations,
    }


def format_move_attribution_console_line(record: Dict[str, Any]) -> str:
    driver = record.get("likely_move_driver") or "Unknown"
    short = record.get("move_attribution_summary") or "Move attribution unavailable"
    if len(short) > 100:
        short = short[:97] + "…"
    ticker = record.get("ticker") or "?"
    return f"      {ticker} | Move: {driver} — {short}"


def _has_context_signals(record: Dict[str, Any]) -> bool:
    return bool(
        record.get("last_earnings_date")
        or record.get("quartr_summary_available")
        or record.get("sector_aligned")
        or str((record.get("data_sources") or {}).get("news", "")).lower() == "available"
    )


def _fetch_ohlcv(ticker: str) -> pd.DataFrame:
    try:
        from src.strategy.catalyst_intelligence import _fetch_ohlcv as catalyst_ohlcv

        return catalyst_ohlcv(ticker)
    except Exception as exc:
        logger.debug("OHLCV reuse failed for move attribution %s: %s", ticker, exc)
        return pd.DataFrame()


def _detect_move_swing(record: Dict[str, Any], ohlcv: pd.DataFrame) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "available": False,
        "move_start_date": None,
        "move_start_price": None,
        "move_pct_since_start": None,
    }
    if ohlcv is None or ohlcv.empty or len(ohlcv) < MOVE_LOOKBACK_DAYS + 2:
        return result

    df = _normalize_ohlcv(ohlcv)
    window = df.iloc[-MOVE_LOOKBACK_DAYS:]
    bias = str(record.get("trade_bias") or "neutral").lower()

    if bias == "short":
        idx = window["Close"].idxmax()
        start_price = float(window.loc[idx, "Close"])
        end_price = float(df["Close"].iloc[-1])
        move_pct = round((end_price - start_price) / start_price * 100, 2) if start_price else None
    else:
        idx = window["Close"].idxmin()
        start_price = float(window.loc[idx, "Close"])
        end_price = float(df["Close"].iloc[-1])
        move_pct = round((end_price - start_price) / start_price * 100, 2) if start_price else None

    if move_pct is None or start_price <= 0:
        return result

    result["available"] = True
    result["move_start_date"] = pd.to_datetime(idx).date().isoformat()
    result["move_start_price"] = round(start_price, 4)
    result["move_pct_since_start"] = move_pct
    if abs(move_pct) < MOVE_LEG_MIN_PCT:
        result["weak_leg"] = True
    return result


def _volume_context(
    record: Dict[str, Any],
    ohlcv: pd.DataFrame,
    swing: Dict[str, Any],
) -> Dict[str, Any]:
    tf = record.get("technical_features") or {}
    if str(tf.get("volume_regime")) == "high":
        return {
            "volume_confirmation": "Confirmed",
            "volume_change_since_move_pct": None,
        }

    ratio = record.get("catalyst_volume_spike_ratio")
    if ratio is not None:
        try:
            r = float(ratio)
            if r >= VOLUME_CONFIRM_RATIO:
                return {
                    "volume_confirmation": "Confirmed",
                    "volume_change_since_move_pct": round((r - 1) * 100, 1),
                }
        except (TypeError, ValueError):
            pass

    if ohlcv is None or ohlcv.empty or not swing.get("available"):
        return {"volume_confirmation": "Missing", "volume_change_since_move_pct": None}

    df = _normalize_ohlcv(ohlcv)
    start_dt = swing.get("move_start_date")
    if not start_dt:
        return {"volume_confirmation": "Missing", "volume_change_since_move_pct": None}

    start_ts = pd.to_datetime(start_dt)
    dates = pd.to_datetime(df.index)
    if getattr(dates, "tz", None) is not None:
        dates = dates.tz_localize(None)
    post = df.loc[dates >= start_ts]
    pre = df.loc[dates < start_ts]
    if len(pre) < 3 or len(post) < 2:
        recent = float(df["Volume"].iloc[-1])
        avg = float(df["Volume"].iloc[-21:-1].mean()) if len(df) >= 22 else 0.0
        if avg <= 0:
            return {"volume_confirmation": "Missing", "volume_change_since_move_pct": None}
        chg = round((recent / avg - 1) * 100, 1)
        label = "Confirmed" if recent / avg >= VOLUME_CONFIRM_RATIO else "Not confirmed"
        return {"volume_confirmation": label, "volume_change_since_move_pct": chg}

    pre_avg = float(pre["Volume"].tail(10).mean())
    post_avg = float(post["Volume"].mean())
    if pre_avg <= 0:
        return {"volume_confirmation": "Missing", "volume_change_since_move_pct": None}
    chg = round((post_avg / pre_avg - 1) * 100, 1)
    if post_avg / pre_avg >= VOLUME_CONFIRM_RATIO or chg >= VOLUME_CHANGE_MIN_PCT:
        label = "Confirmed"
    elif chg > 0:
        label = "Not confirmed"
    else:
        label = "Not confirmed"
    return {"volume_confirmation": label, "volume_change_since_move_pct": chg}


def _related_earnings_event(record: Dict[str, Any]) -> str:
    last = record.get("last_earnings_date") or record.get("quartr_earnings_date")
    if not last:
        return "Missing"
    dt = _to_date(last)
    if dt is None:
        return "Missing"
    days = (datetime.now().date() - dt).days
    quartr = " | Quartr notes on file" if record.get("quartr_summary_available") else ""
    if days <= EARNINGS_EVENT_DAYS:
        return f"{last} ({days}d ago, near move window){quartr}"
    return f"{last} ({days}d ago, not in move window){quartr}"


def _related_news_event(record: Dict[str, Any]) -> str:
    sources = record.get("data_sources") or {}
    if str(sources.get("news", "")).lower() == "available":
        headline = record.get("news_headline") or record.get("top_news_title")
        if headline:
            return str(headline)[:120]
        return "News feed active (headline not stored)"
    sentiment = record.get("sentiment_signal")
    if sentiment and str(sentiment).lower() not in ("missing", "unknown", "none", ""):
        return f"Sentiment signal: {sentiment}"
    return "Missing"


def _sector_aligned_bool(record: Dict[str, Any]) -> Optional[bool]:
    val = record.get("sector_aligned")
    if isinstance(val, bool):
        return val
    return None


def _market_aligned_bool(record: Dict[str, Any]) -> Optional[bool]:
    bias = str(record.get("trade_bias") or "neutral").lower()
    macro = str(record.get("macro_context") or "").lower()
    if not macro or macro == "neutral":
        return None
    if bias == "long" and macro in ("risk_on", "bullish"):
        return True
    if bias == "short" and macro in ("risk_off", "bearish"):
        return True
    if bias == "neutral":
        return None
    return False


def _alignment_text(sector_aligned: Optional[bool], market_aligned: Optional[bool]) -> Tuple[str, str]:
    if sector_aligned is True:
        sector_txt = "Aligned"
    elif sector_aligned is False:
        sector_txt = "Not aligned"
    else:
        sector_txt = "Missing"
    if market_aligned is True:
        market_txt = "Aligned"
    elif market_aligned is False:
        market_txt = "Not aligned"
    else:
        market_txt = "Missing"
    return sector_txt, market_txt


def _classify_move_driver(
    *,
    record: Dict[str, Any],
    swing: Dict[str, Any],
    vol_info: Dict[str, Any],
    earn_event: str,
    news_event: str,
    sector_aligned: Optional[bool],
    market_aligned: Optional[bool],
) -> Tuple[str, List[str]]:
    signals: List[str] = []
    driver_votes: List[str] = []

    earnings_near = "near move window" in earn_event
    if earnings_near:
        signals.append("earnings_near")
        driver_votes.append("Earnings-driven")

    if record.get("quartr_summary_available"):
        signals.append("quartr_notes")
        if earnings_near:
            driver_votes.append("Earnings-driven")
        guidance = (record.get("quartr_research_summary") or "") + str(
            record.get("guidance_comment") or ""
        )
        if "guidance" in guidance.lower() or "outlook" in guidance.lower():
            signals.append("guidance_context")
            driver_votes.append("Guidance-driven")

    reaction = str(record.get("earnings_reaction_label") or "")
    if earnings_near and reaction not in ("", "Missing Data", "No Clear Reaction"):
        signals.append(f"earnings_reaction:{reaction}")
        driver_votes.append("Earnings-driven")

    if sector_aligned is True or record.get("catalyst_type") in (
        "sector momentum",
        "macro move",
    ):
        signals.append("sector_context")
        driver_votes.append("Sector-driven")

    vol_label = vol_info.get("volume_confirmation")
    if vol_label == "Confirmed" or record.get("catalyst_type") == "unusual volume":
        signals.append("volume_confirmed")
        driver_votes.append("Momentum/volume-driven")

    if news_event != "Missing":
        signals.append("news_active")
        driver_votes.append("News-driven")

    if record.get("catalyst_type") == "technical breakout" or record.get("move_quality") == "Technical Breakout Only":
        signals.append("technical_setup")
        driver_votes.append("Technical-only")

    if not swing.get("available") and not signals:
        return "Unknown", signals

    unique_votes = list(dict.fromkeys(driver_votes))
    if len(unique_votes) >= 2:
        return "Mixed", signals
    if len(unique_votes) == 1:
        return unique_votes[0], signals

    if swing.get("available") and abs(float(swing.get("move_pct_since_start") or 0)) >= MOVE_LEG_MIN_PCT:
        if vol_label == "Confirmed":
            return "Momentum/volume-driven", signals
        if sector_aligned is True:
            return "Sector-driven", signals
        return "Technical-only", signals

    return "Unknown", signals


def _build_move_attribution_summary(
    *,
    ticker: str,
    swing: Dict[str, Any],
    vol_info: Dict[str, Any],
    earn_event: str,
    news_event: str,
    sector_aligned: Optional[bool],
    market_aligned: Optional[bool],
    driver: str,
) -> str:
    sector_txt, market_txt = _alignment_text(sector_aligned, market_aligned)
    if not swing.get("available"):
        start_part = "Price move start: Missing (insufficient OHLCV)"
        pct_part = "move %: Missing"
    else:
        start_part = (
            f"Price began moving around {swing.get('move_start_date')} "
            f"from ${swing.get('move_start_price')}"
        )
        pct = swing.get("move_pct_since_start")
        pct_part = f"move {pct:+.1f}% since start" if pct is not None else "move %: Missing"

    vol_chg = vol_info.get("volume_change_since_move_pct")
    vol_conf = vol_info.get("volume_confirmation") or "Missing"
    if vol_chg is not None:
        vol_part = f"Volume {vol_conf.lower()} (≈{vol_chg:+.0f}% vs pre-move avg)"
    else:
        vol_part = f"Volume {vol_conf.lower()}"

    earn_part = (
        f"Earnings context: {earn_event}"
        if earn_event != "Missing"
        else "Earnings context: not near a tagged event"
    )
    sector_part = f"Sector alignment: {sector_txt}"
    market_part = f"Market alignment: {market_txt}"
    news_part = f"News: {news_event}" if news_event != "Missing" else "News: none tagged"

    return (
        f"{ticker}: {start_part}; {pct_part}. {vol_part}. "
        f"{earn_part}. {sector_part}; {market_part}. {news_part}. "
        f"Likely driver: {driver}."
    )


def _attribute_etf_move(record: Dict[str, Any]) -> Dict[str, Any]:
    swing = _detect_move_swing(record, _fetch_ohlcv(str(record.get("ticker", ""))))
    vol_info = _volume_context(record, _fetch_ohlcv(str(record.get("ticker", ""))), swing)
    sector_aligned = _sector_aligned_bool(record)
    market_aligned = _market_aligned_bool(record)
    driver, signals = _classify_move_driver(
        record={**record, "last_earnings_date": None},
        swing=swing,
        vol_info=vol_info,
        earn_event="ETF — earnings N/A",
        news_event=_related_news_event(record),
        sector_aligned=sector_aligned,
        market_aligned=market_aligned,
    )
    if driver == "Earnings-driven":
        driver = "Sector-driven" if sector_aligned is True else "Unknown"
    summary = _build_move_attribution_summary(
        ticker=str(record.get("ticker", "?")),
        swing=swing,
        vol_info=vol_info,
        earn_event="ETF — earnings N/A",
        news_event=_related_news_event(record),
        sector_aligned=sector_aligned,
        market_aligned=market_aligned,
        driver=driver,
    )
    integrations = dict(record.get("data_integrations") or {})
    integrations["move_attribution"] = "etf_context"
    return {
        "move_start_date": swing.get("move_start_date"),
        "move_start_price": swing.get("move_start_price"),
        "move_pct_since_start": swing.get("move_pct_since_start"),
        "volume_confirmation": vol_info.get("volume_confirmation"),
        "volume_change_since_move_pct": vol_info.get("volume_change_since_move_pct"),
        "related_earnings_event": "ETF — earnings N/A",
        "related_news_event": _related_news_event(record),
        "sector_aligned": sector_aligned,
        "market_aligned": market_aligned,
        "likely_move_driver": driver,
        "move_driver_signals": signals,
        "move_attribution_summary": summary,
        "data_integrations": integrations,
    }


def _missing_move_attribution(record: Dict[str, Any], reason: str) -> Dict[str, Any]:
    integrations = dict(record.get("data_integrations") or {})
    integrations["move_attribution"] = "missing"
    return {
        "move_start_date": None,
        "move_start_price": None,
        "move_pct_since_start": None,
        "volume_confirmation": "Missing",
        "volume_change_since_move_pct": None,
        "related_earnings_event": "Missing",
        "related_news_event": "Missing",
        "sector_aligned": None,
        "market_aligned": None,
        "likely_move_driver": "Unknown",
        "move_driver_signals": [reason],
        "move_attribution_summary": f"Move attribution unavailable — {reason}",
        "data_integrations": integrations,
    }


def _normalize_ohlcv(ohlcv: pd.DataFrame) -> pd.DataFrame:
    df = ohlcv.copy()
    idx = df.index
    if getattr(idx, "tz", None) is not None:
        df.index = pd.to_datetime(idx).tz_localize(None)
    else:
        df.index = pd.to_datetime(idx)
    return df


def _to_date(value: Any):
    try:
        import pandas as pd

        if hasattr(value, "date"):
            return value.date()
        return pd.to_datetime(value).date()
    except Exception:
        return None
