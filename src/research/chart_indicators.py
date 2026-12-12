"""CHART-WATCHER1 — local indicator calculations from OHLCV (no TradingView scraping)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.signal import find_peaks

from configs.chart_watcher import CHART_WATCH_CACHE_DIR, TIMEFRAME_CONFIG


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _ema(series: np.ndarray, span: int) -> np.ndarray:
    if len(series) < span:
        return np.full(len(series), np.nan)
    return pd.Series(series).ewm(span=span, adjust=False).mean().values


def _sma(series: np.ndarray, window: int) -> np.ndarray:
    if len(series) < window:
        return np.full(len(series), np.nan)
    return pd.Series(series).rolling(window).mean().values


def _rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    if len(close) < period + 1:
        return np.full(len(close), np.nan)
    delta = np.diff(close, prepend=close[0])
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = pd.Series(gain).ewm(alpha=1 / period, adjust=False).mean().values
    avg_loss = pd.Series(loss).ewm(alpha=1 / period, adjust=False).mean().values
    rsi = np.full(len(close), np.nan)
    for i in range(len(close)):
        if np.isnan(avg_gain[i]) or np.isnan(avg_loss[i]):
            continue
        if avg_loss[i] == 0:
            rsi[i] = 100.0 if avg_gain[i] > 0 else 50.0
        else:
            rs = avg_gain[i] / avg_loss[i]
            rsi[i] = 100 - (100 / (1 + rs))
    return rsi


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    if len(close) < period + 1:
        return np.full(len(close), np.nan)
    tr = np.maximum(high - low, np.maximum(np.abs(high - np.roll(close, 1)), np.abs(low - np.roll(close, 1))))
    tr[0] = high[0] - low[0]
    return pd.Series(tr).rolling(period).mean().values


def _bar_vwap(df: pd.DataFrame) -> Optional[float]:
    """Return a typical-price, bar-volume weighted average.

    This is an aggregate-bar proxy.  It is not trade-level VWAP and must not
    be described as order-flow evidence.
    """
    if df.empty or "Volume" not in df.columns:
        return None
    vol = df["Volume"].to_numpy(dtype=float)
    if not np.isfinite(vol).all() or vol.sum() <= 0:
        return None
    typical = (
        df["High"].to_numpy(dtype=float)
        + df["Low"].to_numpy(dtype=float)
        + df["Close"].to_numpy(dtype=float)
    ) / 3.0
    if not np.isfinite(typical).all():
        return None
    return float(np.sum(typical * vol) / np.sum(vol))


def _vwap_snapshot(df: pd.DataFrame, timeframe: str) -> Dict[str, Any]:
    """Build a semantically explicit VWAP proxy for the requested timeframe.

    Intraday bars are anchored to the latest calendar session represented in
    the input.  Daily and weekly bars cannot produce session VWAP, so they use
    an explicitly labelled rolling-bar proxy instead.  The metadata prevents
    either measurement from being mistaken for tick/order-flow VWAP.
    """
    tf = str(timeframe or "").strip()
    intraday = tf in {"5m", "15m", "30m", "45m", "1h"}
    rolling_windows = {"1D": 20, "1W": 13}

    unavailable: Dict[str, Any] = {
        "value": None,
        "available": False,
        "price_above_vwap": None,
        "measurement_type": "unavailable",
        "source_method": "typical_price_x_aggregate_bar_volume",
        "evidence_class": "aggregate_bar_proxy",
        "trade_level_order_flow": False,
        "anchor_start": None,
        "anchor_end": None,
        "window_bars": 0,
        "input_timeframe": tf,
    }
    if df.empty or not isinstance(df.index, pd.DatetimeIndex):
        return unavailable

    if intraday:
        latest_session = df.index[-1].date()
        window = df[df.index.date == latest_session]
        measurement_type = "session_bar_vwap_proxy"
    elif tf in rolling_windows:
        window = df.tail(min(rolling_windows[tf], len(df)))
        measurement_type = "rolling_bar_vwap_proxy"
    else:
        return unavailable

    value = _bar_vwap(window)
    if value is None:
        return unavailable
    price = _safe_float(df["Close"].iloc[-1])
    return {
        "value": round(value, 2),
        "available": True,
        "price_above_vwap": price > value if price is not None else None,
        "measurement_type": measurement_type,
        "source_method": "typical_price_x_aggregate_bar_volume",
        "evidence_class": "aggregate_bar_proxy",
        "trade_level_order_flow": False,
        "anchor_start": str(window.index[0]),
        "anchor_end": str(window.index[-1]),
        "window_bars": len(window),
        "input_timeframe": tf,
    }


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index)
    agg = {
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }
    cols = [c for c in agg if c in out.columns]
    resampled = out[cols].resample(rule).agg({c: agg[c] for c in cols}).dropna(how="any")
    resampled.attrs["resampled_from"] = rule
    return resampled


def fetch_ohlcv_for_timeframe(
    ticker: str,
    timeframe: str,
    *,
    safe: bool = True,
    refresh: bool = False,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Fetch OHLCV for a chart-watcher timeframe. Never fabricates bars."""
    sym = ticker.upper().strip()
    tf = timeframe.strip()
    cfg = TIMEFRAME_CONFIG.get(tf)
    meta: Dict[str, Any] = {"ticker": sym, "timeframe": tf, "source": "missing", "warnings": []}
    if not cfg:
        meta["warnings"].append(f"Unsupported timeframe: {tf}")
        return pd.DataFrame(), meta

    from src.data_fetchers.ohlcv_cache import fetch_with_cache

    period = cfg["period"]
    interval = cfg["interval"]
    df, fetch_meta = fetch_with_cache(sym, period, interval, prefer_cache=safe and not refresh)
    meta.update(fetch_meta)
    meta["yahoo_period"] = period
    meta["yahoo_interval"] = interval

    if df is None or df.empty:
        meta["warnings"].append("No OHLCV returned from provider")
        return pd.DataFrame(), meta

    if cfg.get("resample_from"):
        base_len = len(df)
        df = resample_ohlcv(df, cfg["resample_from"])
        meta["resampled"] = True
        meta["resample_rule"] = cfg["resample_from"]
        meta["bars_before_resample"] = base_len
        meta["bars_after_resample"] = len(df)
        if len(df) < 20:
            meta["warnings"].append("Weak data quality after resampling — interpret with caution")

    meta["bars"] = len(df)
    meta["source"] = fetch_meta.get("source", "yahoo")
    return df, meta


def detect_support_resistance_zones(
    df: pd.DataFrame,
    *,
    timeframe: str,
    lookback: int = 60,
) -> List[Dict[str, Any]]:
    """Swing-based support/resistance levels — no invented prices."""
    if df.empty or len(df) < 10:
        return []
    window = df.tail(min(lookback, len(df)))
    high = window["High"].values
    low = window["Low"].values
    close = window["Close"].values
    price = float(close[-1])

    peaks, _ = find_peaks(high, distance=3, prominence=np.std(high) * 0.3)
    troughs, _ = find_peaks(-low, distance=3, prominence=np.std(low) * 0.3)
    zones: List[Dict[str, Any]] = []

    for idx in peaks[-5:]:
        lvl = float(high[idx])
        zones.append(
            {
                "price": round(lvl, 2),
                "type": "resistance",
                "timeframe": timeframe,
                "touches": 1,
                "recency_bars": len(high) - int(idx) - 1,
                "strength": "moderate" if abs(lvl - price) / price < 0.05 else "weak",
                "source_method": "swing_high",
                "confidence": 0.65,
            }
        )
    for idx in troughs[-5:]:
        lvl = float(low[idx])
        zones.append(
            {
                "price": round(lvl, 2),
                "type": "support",
                "timeframe": timeframe,
                "touches": 1,
                "recency_bars": len(low) - int(idx) - 1,
                "strength": "moderate" if abs(lvl - price) / price < 0.05 else "weak",
                "source_method": "swing_low",
                "confidence": 0.65,
            }
        )

    if len(window) >= 2:
        prev = window.iloc[-2]
        zones.append(
            {
                "price": round(float(prev["High"]), 2),
                "type": "previous_bar_high",
                "timeframe": timeframe,
                "touches": 1,
                "recency_bars": 1,
                "strength": "moderate",
                "source_method": "prior_bar",
                "confidence": 0.55,
            }
        )
        zones.append(
            {
                "price": round(float(prev["Low"]), 2),
                "type": "previous_bar_low",
                "timeframe": timeframe,
                "touches": 1,
                "recency_bars": 1,
                "strength": "moderate",
                "source_method": "prior_bar",
                "confidence": 0.55,
            }
        )

    zones.sort(key=lambda z: abs(z["price"] - price))
    return zones[:12]


def compute_chart_indicators(
    df: pd.DataFrame,
    ticker: str,
    timeframe: str,
    *,
    fetch_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute TradingView-style indicator snapshot from local OHLCV."""
    sym = ticker.upper().strip()
    tf = timeframe.strip()
    meta = dict(fetch_meta or {})
    warnings = list(meta.get("warnings") or [])

    if df.empty or len(df) < 20:
        return {
            "ticker": sym,
            "timeframe": tf,
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "status": "insufficient_data",
            "warnings": warnings + ["Insufficient OHLCV bars for indicator calculation"],
            "research_only": True,
        }

    close = df["Close"].values.astype(float)
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    volume = df["Volume"].values.astype(float) if "Volume" in df.columns else np.zeros(len(close))
    price = float(close[-1])

    sma20 = _sma(close, 20)
    sma50 = _sma(close, 50)
    sma200 = _sma(close, 200)
    ema9 = _ema(close, 9)
    ema20 = _ema(close, 20)
    ema50 = _ema(close, 50)
    ema200 = _ema(close, 200)
    rsi_arr = _rsi(close, 14)
    atr_arr = _atr(high, low, close, 14)

    rsi = _safe_float(rsi_arr[-1])
    rsi_prev = _safe_float(rsi_arr[-2]) if len(rsi_arr) > 1 else None
    rsi_slope = round(rsi - rsi_prev, 2) if rsi is not None and rsi_prev is not None else None
    atr = _safe_float(atr_arr[-1])
    atr_pct = round(atr / price * 100, 2) if atr and price else None

    vwap_snapshot = _vwap_snapshot(df, tf)
    vwap = _safe_float(vwap_snapshot.get("value"))
    vwap_available = vwap_snapshot.get("available") is True
    if not vwap_available:
        warnings.append("VWAP unavailable for this timeframe/data window")

    avg_vol20 = float(np.nanmean(volume[-20:])) if len(volume) >= 20 else float(np.nanmean(volume))
    cur_vol = float(volume[-1]) if len(volume) else 0.0
    rel_vol = round(cur_vol / avg_vol20, 2) if avg_vol20 and avg_vol20 > 0 else None
    volume_spike = bool(rel_vol and rel_vol >= 1.5)

    def _above(v: Optional[float]) -> Optional[bool]:
        if v is None:
            return None
        return price > v

    ema_stack = "mixed"
    e20, e50, e200 = _safe_float(ema20[-1]), _safe_float(ema50[-1]), _safe_float(ema200[-1])
    if e20 and e50 and e200:
        if price > e20 > e50 > e200:
            ema_stack = "bullish"
        elif price < e20 < e50 < e200:
            ema_stack = "bearish"

    hh_hl = _trend_structure(high, low)
    trend_label = _trend_label(price, e20, e50, e200, ema_stack, hh_hl)

    candle_range = float(high[-1] - low[-1])
    range_vs_atr = round(candle_range / atr, 2) if atr and atr > 0 else None

    zones = detect_support_resistance_zones(df, timeframe=tf)
    if vwap_available and vwap:
        zones.insert(
            0,
            {
                "price": round(vwap, 2),
                "type": "vwap",
                "timeframe": tf,
                "touches": 1,
                "recency_bars": 0,
                "strength": "moderate",
                "source_method": str(vwap_snapshot.get("measurement_type")),
                "confidence": 0.7 if tf in ("5m", "15m", "30m", "45m", "1h") else 0.5,
            },
        )

    payload = {
        "ticker": sym,
        "timeframe": tf,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "status": "ok",
        "price": round(price, 4),
        "bar_date": str(df.index[-1])[:19],
        "moving_averages": {
            "sma_20": _safe_float(sma20[-1]),
            "sma_50": _safe_float(sma50[-1]),
            "sma_200": _safe_float(sma200[-1]),
            "ema_9": _safe_float(ema9[-1]),
            "ema_20": e20,
            "ema_50": e50,
            "ema_200": e200,
            "price_above_sma20": _above(_safe_float(sma20[-1])),
            "price_above_ema20": _above(e20),
            "price_above_ema50": _above(e50),
            "price_above_ema200": _above(e200),
            "ema_stack": ema_stack,
        },
        "vwap": vwap_snapshot,
        "momentum": {
            "rsi_14": rsi,
            "rsi_slope": rsi_slope,
            "rsi_above_50": rsi > 50 if rsi is not None else None,
            "rsi_overbought": rsi >= 70 if rsi is not None else None,
            "rsi_oversold": rsi <= 30 if rsi is not None else None,
        },
        "volatility": {"atr_14": atr, "atr_pct": atr_pct, "candle_range": round(candle_range, 4), "range_vs_atr": range_vs_atr},
        "volume": {
            "current": cur_vol,
            "avg_20": round(avg_vol20, 0),
            "relative_volume": rel_vol,
            "volume_spike": volume_spike,
        },
        "trend": {"structure": hh_hl, "label": trend_label},
        "zones": zones,
        "ohlcv_meta": {
            "bars": len(df),
            "source": meta.get("source"),
            "resampled": meta.get("resampled", False),
            "resample_rule": meta.get("resample_rule"),
        },
        "warnings": warnings,
        "research_only": True,
    }
    return payload


def _trend_structure(high: np.ndarray, low: np.ndarray) -> str:
    if len(high) < 10:
        return "unknown"
    rh = high[-5:]
    rl = low[-5:]
    if rh[-1] > rh[0] and rl[-1] > rl[0]:
        return "higher_highs_higher_lows"
    if rh[-1] < rh[0] and rl[-1] < rl[0]:
        return "lower_highs_lower_lows"
    return "mixed"


def _trend_label(price: float, e20, e50, e200, stack: str, structure: str) -> str:
    if stack == "bullish" and structure == "higher_highs_higher_lows":
        return "bullish_aligned"
    if stack == "bearish" and structure == "lower_highs_lower_lows":
        return "bearish_aligned"
    if stack == "bullish":
        return "bullish_mixed"
    if stack == "bearish":
        return "bearish_mixed"
    return "neutral"


def indicators_cache_path(ticker: str, timeframe: str) -> Path:
    CHART_WATCH_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CHART_WATCH_CACHE_DIR / f"{ticker.upper()}_{timeframe}_indicators.json"


def save_indicators_cache(payload: Dict[str, Any]) -> str:
    path = indicators_cache_path(payload["ticker"], payload["timeframe"])
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(path)


def load_indicators_cache(ticker: str, timeframe: str) -> Optional[Dict[str, Any]]:
    path = indicators_cache_path(ticker, timeframe)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def refresh_indicator_cache(ticker: str, timeframe: str = "1D", *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Recompute one indicator snapshot from freshly fetched bars and save it; owner-approved 2026-11-12.

    Used by the ThesisIQ morning job before anything reads the cache, so the weekly range's ATR (and the risk plan's
    chart context) come from current bars instead of a stale snapshot. Never fabricates: if the fetch fails or the
    snapshot is not "ok", the existing cache is left exactly as it was and the result says so. A daily bar dated
    today before 16:15 ET is still forming and is dropped, so the ATR uses completed sessions only.
    """
    from zoneinfo import ZoneInfo

    sym, tf = ticker.upper().strip(), timeframe.strip()
    previous = (load_indicators_cache(sym, tf) or {}).get("bar_date")
    out: Dict[str, Any] = {"ticker": sym, "timeframe": tf, "previous_bar_date": str(previous)[:10] if previous else None}
    df, meta = fetch_ohlcv_for_timeframe(sym, tf, safe=False, refresh=True)
    if df is None or df.empty:
        return {**out, "status": "fetch_failed", "saved": False, "warnings": meta.get("warnings") or []}
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if tf == "1D" and pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d") == et.strftime("%Y-%m-%d") and (et.hour, et.minute) < (16, 15):
        df = df.iloc[:-1]
        out["dropped_forming_bar"] = et.strftime("%Y-%m-%d")
    indicators = compute_chart_indicators(df, sym, tf, fetch_meta=meta)
    if indicators.get("status") != "ok":
        return {**out, "status": "not_ok", "saved": False, "warnings": indicators.get("warnings") or []}
    save_indicators_cache(indicators)
    return {**out, "status": "ok", "saved": True, "bar_date": str(indicators.get("bar_date"))[:10],
            "atr_14": (indicators.get("volatility") or {}).get("atr_14"), "source": meta.get("source")}
