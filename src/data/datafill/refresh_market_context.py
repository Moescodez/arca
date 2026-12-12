"""DATAFILL1 — market context (SPY/QQQ/VIX/sector) refresh."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report

ROOT = Path(__file__).resolve().parents[3]
MARKET_CACHE = ROOT / "data" / "cache" / "market_context"

BENCHMARK_TICKERS = ("SPY", "QQQ", "^VIX", "SMH", "SOXX", "SOXL", "SOXS")


def _ema_trend(closes: List[float]) -> str:
    if len(closes) < 20:
        return "insufficient_data"
    recent = closes[-1]
    ema20 = sum(closes[-20:]) / 20
    if recent > ema20 * 1.01:
        return "bullish"
    if recent < ema20 * 0.99:
        return "bearish"
    return "neutral"


def _analyze_benchmark(ticker: str, *, refresh: bool) -> Dict[str, Any]:
    from src.data.multi_source_fetcher import fetch_ohlcv_multi_source

    sym = ticker.upper()
    try:
        ohlcv = fetch_ohlcv_multi_source(sym, period="6mo", refresh=refresh)
        closes_map = ohlcv.get("closes") or {}
        close = None
        for v in closes_map.values():
            try:
                close = float(v)
                break
            except (TypeError, ValueError):
                continue
        trend = "missing"
        ohlcv_source = "multi_source_cache"
        if close:
            from src.data_fetchers.ohlcv_cache import fetch_with_cache, is_stale, read_cache

            df, fetch_info = fetch_with_cache(sym, period="6mo", interval="1d", prefer_cache=not refresh)
            ohlcv_source = str(fetch_info.get("source") or ohlcv_source)
            _, meta = read_cache(sym, period="6mo", interval="1d")
            if df is not None and not df.empty and "Close" in df.columns:
                closes = [float(x) for x in df["Close"].tail(200).tolist() if x == x]
                trend = _ema_trend(closes)
                from src.utils.market_session import get_market_session

                session = get_market_session()
                if is_stale(meta) and not session.uses_last_close:
                    trend = "stale" if trend in ("bullish", "bearish", "neutral") else trend
            elif not refresh:
                trend = "missing"
        return {
            "ticker": sym,
            "close": close,
            "trend_20ema": trend,
            "ohlcv_source": ohlcv_source,
            "status": ohlcv.get("status") or "Missing",
            "stale_warning": bool(ohlcv.get("corroborated", {}).get("stale_sources")),
        }
    except Exception as exc:
        return {"ticker": sym, "status": "ERROR", "error": str(exc)[:120]}


def refresh_market_context(*, safe: bool = True) -> Dict[str, Any]:
    MARKET_CACHE.mkdir(parents=True, exist_ok=True)
    benchmarks = {}
    for sym in BENCHMARK_TICKERS:
        benchmarks[sym] = _analyze_benchmark(sym, refresh=safe)

    spy = benchmarks.get("SPY", {})
    qqq = benchmarks.get("QQQ", {})
    vix = benchmarks.get("^VIX", {})
    smh = benchmarks.get("SMH", {})

    risk_on = spy.get("trend_20ema") == "bullish" and qqq.get("trend_20ema") in ("bullish", "neutral")
    vix_level = vix.get("close")
    vix_regime = "unknown"
    if vix_level is not None:
        try:
            v = float(vix_level)
            vix_regime = "elevated" if v >= 25 else "moderate" if v >= 18 else "low"
        except (TypeError, ValueError):
            pass

    payload = {
        "title": "Market Context (DATAFILL1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": "datafill_refresh_market_context",
        "benchmarks": benchmarks,
        "spy_trend": spy.get("trend_20ema"),
        "qqq_trend": qqq.get("trend_20ema"),
        "vix_level": vix_level,
        "vix_regime": vix_regime if vix_level is not None else "missing",
        "semiconductor_etf_trend": smh.get("trend_20ema"),
        "risk_on_off_label": "risk_on" if risk_on else "risk_off",
        "freshness_note": "Cache refreshed" if safe else "check-only",
        "next_command": None if spy.get("trend_20ema") in ("bullish", "bearish", "neutral") else "python main.py refresh-market-context --safe",
    }
    cache_path = MARKET_CACHE / "market_context_latest.json"
    cache_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    payload["cache_path"] = str(cache_path)
    return payload


def load_market_context_cache() -> Optional[Dict[str, Any]]:
    path = MARKET_CACHE / "market_context_latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_market_context_report(payload: Dict[str, Any]) -> Dict[str, str]:
    md = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    md.append(f"- SPY trend: {payload.get('spy_trend', '—')}")
    md.append(f"- QQQ trend: {payload.get('qqq_trend', '—')}")
    md.append(f"- VIX regime: {payload.get('vix_regime', '—')} ({payload.get('vix_level', '—')})")
    md.append(f"- Semiconductor ETF: {payload.get('semiconductor_etf_trend', '—')}")
    md.append(f"- Risk label: {payload.get('risk_on_off_label', '—')}")
    return write_report("market_context", payload, md_lines=md)
