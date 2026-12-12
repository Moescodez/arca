"""Ticker research orchestrator — market data, macro, holdings, unified state export."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.signal import find_peaks

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.utils.atomic_json import atomic_write_json
from src.research.pipeline_config import load_pipeline_config
from src.research.ticker_data import company_dir
from src.utils.instrument_id import normalize_instrument_id

ROOT = Path(__file__).resolve().parents[2]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_ticker(ticker: str) -> str:
    return normalize_instrument_id(ticker)


def _output_dir(ticker: str) -> Path:
    return company_dir(_normalize_ticker(ticker))


def _output_path(ticker: str) -> Path:
    return _output_dir(ticker) / "unified_state.json"


def _safe_float(val: Any, digits: int = 4) -> Optional[float]:
    try:
        if val is None or (isinstance(val, float) and (np.isnan(val) or np.isinf(val))):
            return None
        return round(float(val), digits)
    except (TypeError, ValueError):
        return None


def _rsi(close: np.ndarray, period: int = 14) -> Optional[float]:
    if len(close) < period + 1:
        return None
    delta = np.diff(close)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = np.mean(gain[-period:])
    avg_loss = np.mean(loss[-period:])
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> Optional[float]:
    if len(close) < period + 1:
        return None
    tr1 = high[1:] - low[1:]
    tr2 = np.abs(high[1:] - close[:-1])
    tr3 = np.abs(low[1:] - close[:-1])
    tr = np.maximum(np.maximum(tr1, tr2), tr3)
    if len(tr) < period:
        return None
    return round(float(np.mean(tr[-period:])), 4)


def _sma(series: pd.Series, window: int) -> Optional[float]:
    if len(series) < window:
        return None
    return _safe_float(series.tail(window).mean(), digits=2)


def _classify_trend(close: float, sma50: Optional[float], sma200: Optional[float]) -> str:
    if sma50 is None or sma200 is None:
        return "CONSOLIDATING"
    if close > sma50 > sma200:
        return "BULLISH"
    if close < sma50 < sma200:
        return "BEARISH"
    return "CONSOLIDATING"


def _support_resistance_levels(
    high: np.ndarray, low: np.ndarray, lookback: int
) -> Tuple[List[float], List[float]]:
    if len(high) < 5:
        return [], []
    h = high[-lookback:]
    l = low[-lookback:]
    prom = max(float(np.std(h)) * 0.3, 0.01)
    peak_idx, _ = find_peaks(h, distance=3, prominence=prom)
    trough_idx, _ = find_peaks(-l, distance=3, prominence=max(float(np.std(l)) * 0.3, 0.01))
    resistances = sorted({round(float(h[i]), 2) for i in peak_idx})
    supports = sorted({round(float(l[i]), 2) for i in trough_idx})
    return supports, resistances


def compute_volume_delta_proxy(
    high: float, low: float, close: float, volume: float
) -> Dict[str, Any]:
    """Estimate close-location volume shares from one aggregate OHLCV bar.

    The legacy ``buyer_*``/``seller_*`` keys remain for compatibility, but the
    values are not signed trade delta and are never order-flow evidence.
    """
    disclosure = {
        "measurement_type": "ohlcv_close_location_volume_proxy",
        "evidence_class": "aggregate_bar_proxy",
        "trade_level_order_flow": False,
        "signed_volume_delta_available": False,
    }
    vol = float(volume or 0)
    if vol <= 0:
        return {
            **disclosure,
            "close_location": None,
            "buyer_vol_delta": 0,
            "seller_vol_delta": 0,
            "upper_close_location_volume_proxy": 0,
            "lower_close_location_volume_proxy": 0,
            "buyer_ratio_pct": None,
            "seller_ratio_pct": None,
        }
    span = float(high) - float(low)
    close_location = 0.5 if span <= 0 else (float(close) - float(low)) / span
    buyer_vol_delta = vol * close_location
    seller_vol_delta = vol * (1.0 - close_location)
    buyer_ratio_pct = round(buyer_vol_delta / vol * 100.0, 2)
    seller_ratio_pct = round(seller_vol_delta / vol * 100.0, 2)
    return {
        **disclosure,
        "close_location": round(close_location, 4),
        "buyer_vol_delta": int(round(buyer_vol_delta)),
        "seller_vol_delta": int(round(seller_vol_delta)),
        "upper_close_location_volume_proxy": int(round(buyer_vol_delta)),
        "lower_close_location_volume_proxy": int(round(seller_vol_delta)),
        "buyer_ratio_pct": buyer_ratio_pct,
        "seller_ratio_pct": seller_ratio_pct,
    }


def _build_sr_block(df: pd.DataFrame, lookback: int) -> Dict[str, Any]:
    if df.empty or "High" not in df.columns or "Low" not in df.columns:
        return {"supports": [], "resistances": [], "lookback_bars": lookback}
    high = df["High"].astype(float).values
    low = df["Low"].astype(float).values
    lb = min(lookback, len(df))
    supports, resistances = _support_resistance_levels(high, low, lb)
    return {
        "supports": supports,
        "resistances": resistances,
        "lookback_bars": lb,
    }


def _fetch_interval_ohlcv(ticker: str, period: str, interval: str) -> Tuple[pd.DataFrame, List[str]]:
    missing: List[str] = []
    fetcher = YahooDataFetcher(cache_ttl=60)
    meta = fetcher.get_data_with_meta(ticker, period=period, interval=interval)
    df = meta.dataframe.copy()
    if df.empty:
        missing.append(f"ohlcv_{interval}")
    return df, missing


def _fetch_ohlcv(ticker: str, lookback_days: int) -> Tuple[pd.DataFrame, List[str]]:
    missing: List[str] = []
    fetcher = YahooDataFetcher(cache_ttl=60)
    meta = fetcher.get_data_with_meta(ticker, period="1y", interval="1d")
    df = meta.dataframe.copy()
    if df.empty:
        missing.append("ohlcv")
        return df, missing
    df = df.tail(lookback_days)
    return df, missing


def _build_market_data(df: pd.DataFrame, missing: List[str], *, sr_lookback: int = 50) -> Dict[str, Any]:
    if df.empty or "Close" not in df.columns:
        missing.append("market_data")
        return {
            "last_close": None,
            "volume": None,
            "avg_volume_20d": None,
            "rvol": None,
            "rsi_14": None,
            "atr_14": None,
            "sma_20": None,
            "sma_50": None,
            "sma_200": None,
            "bars_fetched": 0,
            "last_bar_date": None,
        }

    close = df["Close"].astype(float)
    high = df["High"].astype(float).values
    low = df["Low"].astype(float).values
    volume = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(np.zeros(len(df)))

    last_close = _safe_float(close.iloc[-1], digits=2)
    last_volume = int(volume.iloc[-1]) if not pd.isna(volume.iloc[-1]) else None
    avg_vol_20 = _safe_float(volume.tail(20).mean(), digits=0)
    rvol = None
    if avg_vol_20 and avg_vol_20 > 0 and last_volume is not None:
        rvol = round(last_volume / avg_vol_20, 2)

    close_arr = close.values
    supports, resistances = _support_resistance_levels(high, low, min(sr_lookback, len(df)))

    return {
        "last_close": last_close,
        "volume": last_volume,
        "avg_volume_20d": avg_vol_20,
        "rvol": rvol,
        "rsi_14": _rsi(close_arr, 14),
        "atr_14": _atr(high, low, close_arr, 14),
        "sma_20": _sma(close, 20),
        "sma_50": _sma(close, 50),
        "sma_200": _sma(close, 200),
        "bars_fetched": len(df),
        "last_bar_date": str(df.index[-1])[:10],
        "_sr_supports": supports,
        "_sr_resistances": resistances,
    }


def _fetch_macro_close(symbol: str) -> Tuple[Optional[float], bool]:
    try:
        data = yf.download(symbol, period="5d", interval="1d", progress=False, timeout=20)
        if data is None or data.empty:
            return None, False
        if isinstance(data.columns, pd.MultiIndex):
            data.columns = data.columns.droplevel(1)
        close = data["Close"].dropna()
        if close.empty:
            return None, False
        return round(float(close.iloc[-1]), 2), True
    except Exception:
        return None, False


def _fetch_holdings(ticker: str, config: Dict[str, Any]) -> Dict[str, Any]:
    sym = _normalize_ticker(ticker)
    holdings: List[Dict[str, Any]] = []
    source = "none"
    fallback_map = config.get("etf_holdings_fallback") or {}
    fallback = fallback_map.get(sym) or []

    try:
        t = yf.Ticker(sym)
        raw = None
        funds = getattr(t, "funds_data", None)
        if funds is not None:
            raw = getattr(funds, "top_holdings", None)
        if raw is None:
            get_funds = getattr(t, "get_funds_data", None)
            if callable(get_funds):
                fd = get_funds()
                raw = getattr(fd, "top_holdings", None) if fd else None
        if raw is not None and not (hasattr(raw, "empty") and raw.empty):
            df = raw if isinstance(raw, pd.DataFrame) else pd.DataFrame(raw)
            sym_col = next((c for c in df.columns if str(c).lower() in ("symbol", "ticker", "holding")), None)
            wt_col = next(
                (c for c in df.columns if "weight" in str(c).lower() or "%" in str(c)),
                None,
            )
            if sym_col is not None:
                for _, row in df.head(10).iterrows():
                    h_sym = str(row[sym_col]).upper().strip()
                    weight = _safe_float(row[wt_col], digits=2) if wt_col else None
                    if weight is not None and weight <= 1.0:
                        weight = round(weight * 100, 2)
                    holdings.append({"symbol": h_sym, "weight_pct": weight})
                if holdings:
                    source = "live"
    except Exception:
        pass

    if not holdings and fallback:
        holdings = [dict(h) for h in fallback]
        source = "fallback"

    return {"source": source, "top_holdings": holdings}


def run_ticker_research(ticker: str, *, run_analysts: bool = True) -> Dict[str, Any]:
    """Fetch market/macro/holdings data for any ticker and write unified_state.json."""
    sym = _normalize_ticker(ticker)
    config = load_pipeline_config(sym)
    lookback = int(config.get("lookback_days") or 250)
    sr_lookback = int(config.get("sr_lookback_days") or 50)
    macro_symbols = config.get("macro_symbols") or {"vix": "^VIX", "tnx": "^TNX"}
    placeholders = config.get("macro_placeholders") or {"vix": 15.0, "tnx": 4.2}

    out_dir = _output_dir(sym)
    out_path = _output_path(sym)

    print(f"📊 Ticker Orchestrator — {sym} ({lookback}-day market data)...")
    missing: List[str] = []

    df, ohlcv_missing = _fetch_ohlcv(sym, lookback)
    missing.extend(ohlcv_missing)

    weekly_lookback = int(config.get("weekly_sr_lookback_bars") or 52)
    weekly_df, weekly_missing = _fetch_interval_ohlcv(sym, period="2y", interval="1wk")
    missing.extend(weekly_missing)

    market_raw = _build_market_data(df, missing, sr_lookback=sr_lookback)
    supports = market_raw.pop("_sr_supports", [])
    resistances = market_raw.pop("_sr_resistances", [])
    market_data = {k: v for k, v in market_raw.items() if not k.startswith("_")}

    daily_sr = _build_sr_block(df, sr_lookback)
    weekly_sr = _build_sr_block(weekly_df, weekly_lookback)

    volume_delta: Dict[str, Any] = {}
    if not df.empty and "High" in df.columns:
        last = df.iloc[-1]
        vol_delta = compute_volume_delta_proxy(
            float(last["High"]),
            float(last["Low"]),
            float(last["Close"]),
            float(last.get("Volume") or 0),
        )
        volume_delta = {**vol_delta, "bar_date": str(df.index[-1])[:10]}

    print("🌐 Fetching macro context (^VIX, ^TNX)...")
    vix_close, vix_ok = _fetch_macro_close(str(macro_symbols.get("vix", "^VIX")))
    tnx_close, tnx_ok = _fetch_macro_close(str(macro_symbols.get("tnx", "^TNX")))
    if not vix_ok:
        vix_close = placeholders.get("vix", 15.0)
        missing.append("vix")
    if not tnx_ok:
        tnx_close = placeholders.get("tnx", 4.2)
        missing.append("tnx")

    macro = {"vix": vix_close, "tnx": tnx_close}

    print("📋 Loading holdings (ETF when available)...")
    holdings = _fetch_holdings(sym, config)

    last_close = market_data.get("last_close") or 0.0
    sma50 = market_data.get("sma_50")
    sma200 = market_data.get("sma_200")
    trend_class = _classify_trend(float(last_close), sma50, sma200)

    state: Dict[str, Any] = {
        "ticker": sym,
        "generated_at": _now_iso(),
        "pipeline_config": {"lookback_days": lookback, "sr_lookback_days": sr_lookback},
        "market_data": market_data,
        "macro": macro,
        "holdings": holdings,
        "trend": {
            "classification": trend_class,
            "close": last_close,
            "sma_50": sma50,
            "sma_200": sma200,
        },
        "support_resistance": {
            "lookback_days": sr_lookback,
            "supports": supports,
            "resistances": resistances,
            "daily": daily_sr,
            "weekly": weekly_sr,
        },
        "volume_delta": volume_delta,
        "missing_data": sorted(set(missing)),
    }

    from src.research.ticker_data import resolve_instrument_type

    state["type"] = resolve_instrument_type(sym, state)

    atomic_write_json(out_path, state, indent=2, sort_keys=False, trailing_newline=True)
    print(f"✅ Unified state saved → {out_path}")

    analyst_result: Dict[str, Any] = {}
    if run_analysts:
        from src.research.ticker_analyst_network import run_analyst_network

        print(f"🧠 Running structured analyst network for {sym}...")
        analyst_result = run_analyst_network(sym, out_path)

    return {
        "status": "ok",
        "path": str(out_path),
        "analyst_evaluations_path": analyst_result.get("output_path"),
        "ticker": sym,
        "trend": trend_class,
        "missing_data": state["missing_data"],
        "unified_state": state,
        "analyst_evaluations": analyst_result,
    }


def run_qqq_research() -> Dict[str, Any]:
    """Backward-compatible alias for QQQ pipeline."""
    return run_ticker_research("QQQ")
