"""Phase 13-Lite — rules-only Market Pulse engine (no LLM, no trade advice)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import yaml

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE_PATH = ROOT / "configs" / "market_pulse_universe.yaml"
OUTPUT_DIR = ROOT / "data" / "research" / "market_pulse"
LATEST_PATH = OUTPUT_DIR / "latest.json"
HISTORY_PATH = OUTPUT_DIR / "history.jsonl"

FORBIDDEN_PHRASES = ("buy now", "sell now", "trade now", "must enter", "guaranteed profit")
STALE_HOURS = 36
CORE_INDEX_SYMBOLS = ("SPY", "QQQ", "IWM", "DIA")


def load_universe() -> Dict[str, Any]:
    if not UNIVERSE_PATH.exists():
        return {"groups": {}}
    return yaml.safe_load(UNIVERSE_PATH.read_text(encoding="utf-8")) or {"groups": {}}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return None
        return float(val)
    except (TypeError, ValueError):
        return None


def _ma(series: pd.Series, window: int) -> Optional[float]:
    if series is None or len(series) < window:
        return None
    return _safe_float(series.tail(window).mean())


def _pct_change(series: pd.Series, periods: int = 1) -> Optional[float]:
    if series is None or len(series) <= periods:
        return None
    prev = _safe_float(series.iloc[-1 - periods])
    cur = _safe_float(series.iloc[-1])
    if prev is None or cur is None or prev == 0:
        return None
    return round((cur - prev) / prev * 100, 2)


def _trend_label(close: float, ma20: Optional[float], ma50: Optional[float]) -> str:
    if ma20 is None or ma50 is None:
        return "unknown"
    if close > ma20 > ma50:
        return "bullish"
    if close < ma20 < ma50:
        return "bearish"
    if close > ma20:
        return "bullish_lean"
    if close < ma20:
        return "bearish_lean"
    return "mixed"


def _volume_status(df: pd.DataFrame) -> str:
    if df.empty or "Volume" not in df.columns or len(df) < 21:
        return "unknown"
    vol = df["Volume"].astype(float)
    today = _safe_float(vol.iloc[-1])
    avg20 = _safe_float(vol.tail(21).iloc[:-1].mean())
    if today is None or avg20 is None or avg20 == 0:
        return "unknown"
    ratio = today / avg20
    if ratio >= 1.25:
        return "elevated"
    if ratio <= 0.75:
        return "light"
    return "normal"


def _freshness_hours(df: pd.DataFrame) -> Optional[float]:
    if df.empty:
        return None
    try:
        last_ts = pd.Timestamp(df.index[-1])
        if last_ts.tzinfo is None:
            last_ts = last_ts.tz_localize("UTC")
        else:
            last_ts = last_ts.tz_convert("UTC")
        delta = datetime.now(timezone.utc) - last_ts.to_pydatetime()
        return round(delta.total_seconds() / 3600, 1)
    except Exception:
        return None


def analyze_symbol(
    symbol: str,
    meta: Dict[str, Any],
    *,
    fetcher: YahooDataFetcher,
    spy_df: Optional[pd.DataFrame] = None,
    fast: bool = False,
) -> Dict[str, Any]:
    period = "3mo" if fast else "1y"
    meta_fetch = fetcher.get_data_with_meta(symbol, period=period, interval="1d")
    df = meta_fetch.dataframe
    warnings: List[str] = []

    if df.empty:
        return {
            "symbol": symbol,
            "category": meta.get("category"),
            "role": meta.get("role"),
            "status": "missing",
            "price": None,
            "change_pct": None,
            "trend": "unknown",
            "ma20": None,
            "ma50": None,
            "ma200": None,
            "rs_vs_spy": None,
            "volume_status": "unknown",
            "freshness_hours": None,
            "source": meta_fetch.source,
            "warnings": [meta_fetch.reason or "OHLCV missing"],
            "bullish_meaning": meta.get("bullish_meaning"),
            "bearish_meaning": meta.get("bearish_meaning"),
            "risk_on_off_interpretation": meta.get("risk_on_off_interpretation"),
            "fallback_symbol": meta.get("fallback_symbol"),
        }

    close_series = df["Close"].astype(float)
    close = _safe_float(close_series.iloc[-1])
    change_pct = _pct_change(close_series, 1)
    ma20 = _ma(close_series, 20)
    ma50 = _ma(close_series, 50)
    ma200 = _ma(close_series, 200) if len(close_series) >= 200 else None
    trend = _trend_label(close or 0, ma20, ma50) if close is not None else "unknown"

    rs_vs_spy = None
    if spy_df is not None and not spy_df.empty and len(close_series) >= 21 and len(spy_df) >= 21:
        sym_ret = _pct_change(close_series, 20)
        spy_ret = _pct_change(spy_df["Close"].astype(float), 20)
        if sym_ret is not None and spy_ret is not None:
            rs_vs_spy = round(sym_ret - spy_ret, 2)

    freshness = _freshness_hours(df)
    if freshness is not None and freshness > STALE_HOURS:
        warnings.append(f"Stale data ({freshness:.0f}h old)")

    if meta_fetch.fallback_used:
        warnings.append(f"Used period fallback: {meta_fetch.fallback_used}")

    return {
        "symbol": symbol,
        "category": meta.get("category"),
        "role": meta.get("role"),
        "status": "ok",
        "price": close,
        "change_pct": change_pct,
        "trend": trend,
        "ma20": round(ma20, 2) if ma20 is not None else None,
        "ma50": round(ma50, 2) if ma50 is not None else None,
        "ma200": round(ma200, 2) if ma200 is not None else None,
        "rs_vs_spy": rs_vs_spy,
        "volume_status": _volume_status(df),
        "freshness_hours": freshness,
        "source": meta_fetch.source,
        "warnings": warnings,
        "bullish_meaning": meta.get("bullish_meaning"),
        "bearish_meaning": meta.get("bearish_meaning"),
        "risk_on_off_interpretation": meta.get("risk_on_off_interpretation"),
        "fallback_symbol": meta.get("fallback_symbol"),
    }


def _score_trend(items: List[Dict[str, Any]]) -> Tuple[int, int, int]:
    bull = bear = mixed = 0
    for it in items:
        if it.get("status") != "ok":
            continue
        t = str(it.get("trend") or "")
        if t in ("bullish", "bullish_lean"):
            bull += 1
        elif t in ("bearish", "bearish_lean"):
            bear += 1
        else:
            mixed += 1
    return bull, bear, mixed


def _group_label(bull: int, bear: int, mixed: int, *, missing: int = 0) -> str:
    if missing and bull + bear + mixed == 0:
        return "Needs Refresh"
    total = bull + bear + mixed
    if total == 0:
        return "Needs Refresh"
    if bull >= bear + mixed and bull > 0:
        return "Bullish Lean"
    if bear >= bull + mixed and bear > 0:
        return "Bearish Lean"
    if mixed >= bull and mixed >= bear:
        return "Mixed Tape"
    return "Not Clean Yet"


def _read_group(symbols: List[Dict[str, Any]], group_key: str, group_meta: Dict[str, Any]) -> Dict[str, Any]:
    bull, bear, mixed = _score_trend(symbols)
    missing = sum(1 for s in symbols if s.get("status") != "ok")
    label = _group_label(bull, bear, mixed, missing=missing)
    highlights = []
    for s in symbols:
        if s.get("status") != "ok":
            continue
        if s.get("change_pct") is not None:
            highlights.append(f"{s['symbol']} {s['change_pct']:+.1f}%")
    return {
        "group_key": group_key,
        "label": group_meta.get("label") or group_key,
        "read_label": label,
        "bull_count": bull,
        "bear_count": bear,
        "mixed_count": mixed,
        "missing_count": missing,
        "highlights": highlights[:4],
        "symbols": symbols,
    }


def _volatility_read(vix: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not vix or vix.get("status") != "ok":
        return {
            "group_key": "volatility",
            "label": "Volatility Pressure",
            "read_label": "Needs Refresh",
            "detail": "VIX data missing",
            "symbols": [vix] if vix else [],
        }
    price = vix.get("price") or 0
    change = vix.get("change_pct") or 0
    if price >= 25 or change >= 5:
        read = "Risk Too High"
        detail = "Elevated volatility — stress elevated"
    elif price >= 20 or change >= 2:
        read = "Bearish Lean"
        detail = "Volatility rising — caution on risk appetite"
    elif price <= 14 and change <= -2:
        read = "Bullish Lean"
        detail = "Volatility compressing — calmer tape"
    else:
        read = "Mixed Tape"
        detail = f"VIX ~{price:.1f} — neutral volatility zone"
    return {
        "group_key": "volatility",
        "label": "Volatility Pressure",
        "read_label": read,
        "detail": detail,
        "symbols": [vix],
    }


def _derive_market_mood(
    core: Dict[str, Any],
    vol: Dict[str, Any],
    tech: Dict[str, Any],
    core_missing: bool,
) -> str:
    if core_missing:
        return "Missing Key Data"
    core_label = core.get("read_label") or ""
    vol_label = vol.get("read_label") or ""
    if vol_label == "Risk Too High":
        return "Choppy"
    if core_label == "Bullish Lean" and vol_label in ("Bullish Lean", "Mixed Tape"):
        return "Bullish"
    if core_label == "Bearish Lean" and vol_label in ("Bearish Lean", "Risk Too High"):
        return "Bearish"
    if core_label == "Mixed Tape" or vol_label == "Mixed Tape":
        return "Mixed"
    if core_label == "Not Clean Yet":
        return "Choppy"
    return "Mixed"


def _derive_risk_mode(
    core: Dict[str, Any],
    vol: Dict[str, Any],
    rates: Dict[str, Any],
    dollar: Dict[str, Any],
    sectors: Dict[str, Any],
    crypto: Dict[str, Any],
) -> str:
    vol_label = vol.get("read_label") or ""
    if vol_label == "Risk Too High":
        return "Not Clean"
    core_label = core.get("read_label") or ""
    rates_label = rates.get("read_label") or ""
    dollar_label = dollar.get("read_label") or ""
    sector_label = sectors.get("read_label") or ""
    crypto_label = crypto.get("read_label") or ""

    defensive_signals = 0
    if rates_label == "Bullish Lean":  # bonds bid
        defensive_signals += 1
    if dollar_label == "Bullish Lean":
        defensive_signals += 1
    if sector_label == "Bearish Lean":
        defensive_signals += 1

    if core_label == "Bullish Lean" and vol_label in ("Bullish Lean", "Mixed Tape") and defensive_signals == 0:
        if crypto_label == "Bullish Lean":
            return "Risk-On"
        return "Risk-On"
    if core_label == "Bearish Lean" or vol_label == "Bearish Lean" or defensive_signals >= 2:
        return "Risk-Off"
    if sector_label == "Mixed Tape" and core_label != rates_label:
        return "Rotation"
    if defensive_signals >= 1:
        return "Defensive"
    return "Not Clean"


def _derive_final_label(mood: str, risk_mode: str, vol: Dict[str, Any]) -> str:
    if mood == "Missing Key Data":
        return "Missing Key Data"
    if vol.get("read_label") == "Risk Too High":
        return "Risk Too High"
    if mood == "Choppy" or risk_mode == "Not Clean":
        return "Not Clean Yet"
    if mood in ("Bullish", "Mixed") and risk_mode in ("Risk-On", "Rotation"):
        return "Worth Watching"
    return "Keep Watching"


def _what_to_watch(groups: Dict[str, Any], mood: str) -> List[str]:
    items: List[str] = []
    if mood == "Missing Key Data":
        items.append("Refresh market pulse — core index data missing")
        return items
    vol = groups.get("volatility") or {}
    if vol.get("read_label") == "Risk Too High":
        items.append("Volatility elevated — watch VIX and index trend alignment")
    core = groups.get("core_index") or {}
    if core.get("read_label") == "Bullish Lean":
        items.append("Core indices leaning bullish — confirm with breadth (IWM)")
    elif core.get("read_label") == "Bearish Lean":
        items.append("Core indices leaning bearish — watch rates and credit (TLT/HYG)")
    tech = groups.get("tech_ai_semis") or {}
    if tech.get("read_label") == "Bullish Lean":
        items.append("Tech/semi leadership intact — monitor SMH vs SPY relative strength")
    elif tech.get("read_label") == "Bearish Lean":
        items.append("Tech/semi lagging — leadership narrowing")
    crypto = groups.get("crypto_risk") or {}
    if crypto.get("read_label") == "Bearish Lean":
        items.append("Crypto risk appetite fading — speculative beta caution")
    if not items:
        items.append("Mixed tape — wait for cleaner index + volatility alignment")
    return items[:5]


def run_market_pulse(
    *,
    groups: Optional[List[str]] = None,
    fast: bool = True,
    save: bool = False,
) -> Dict[str, Any]:
    universe = load_universe()
    all_groups = universe.get("groups") or {}
    selected = groups or list(all_groups.keys())
    fetcher = YahooDataFetcher(cache_ttl=120 if fast else 300)

    spy_meta = fetcher.get_data_with_meta("SPY", period="3mo" if fast else "1y", interval="1d")
    spy_df = spy_meta.dataframe if not spy_meta.dataframe.empty else None

    symbol_rows: Dict[str, Dict[str, Any]] = {}
    group_results: Dict[str, Any] = {}

    for gkey in selected:
        gmeta = all_groups.get(gkey) or {}
        syms_meta = gmeta.get("symbols") or {}
        rows = []
        for sym, smeta in syms_meta.items():
            priority = smeta.get("refresh_priority") or "medium"
            if fast and priority == "low" and gkey not in ("core_index", "volatility"):
                row = analyze_symbol(sym, smeta, fetcher=fetcher, spy_df=spy_df, fast=fast)
            else:
                row = analyze_symbol(sym, smeta, fetcher=fetcher, spy_df=spy_df, fast=fast)
            symbol_rows[sym] = row
            rows.append(row)
        if gkey == "volatility":
            vix = rows[0] if rows else None
            group_results[gkey] = _volatility_read(vix)
        else:
            group_results[gkey] = _read_group(rows, gkey, gmeta)

    core = group_results.get("core_index") or {"read_label": "Needs Refresh", "symbols": []}
    vol = group_results.get("volatility") or {"read_label": "Needs Refresh"}
    tech = group_results.get("tech_ai_semis") or {"read_label": "Needs Refresh"}
    rates = group_results.get("rates_bonds") or {"read_label": "Needs Refresh"}
    dollar = group_results.get("dollar_commodities") or {"read_label": "Needs Refresh"}
    sectors = group_results.get("sectors") or {"read_label": "Needs Refresh"}
    crypto = group_results.get("crypto_risk") or {"read_label": "Needs Refresh"}

    core_ok = [
        s for s in (core.get("symbols") or [])
        if s.get("symbol") in CORE_INDEX_SYMBOLS and s.get("status") == "ok"
    ]
    core_missing = len(core_ok) < 2

    mood = _derive_market_mood(core, vol, tech, core_missing)
    risk_mode = _derive_risk_mode(core, vol, rates, dollar, sectors, crypto)
    final_label = _derive_final_label(mood, risk_mode, vol)
    watch = _what_to_watch(group_results, mood)

    payload = {
        "generated_at": _now_iso(),
        "mode": "rules_only",
        "fast_mode": fast,
        "groups_requested": selected,
        "market_mood": mood,
        "risk_mode": risk_mode,
        "final_label": final_label,
        "groups": group_results,
        "symbols": symbol_rows,
        "what_to_watch": watch,
        "disclaimer": "Research-only market context — not financial advice, not trade execution.",
        "refresh_command": "python main.py market-pulse --save",
    }

    if save:
        save_market_pulse(payload)
    return payload


def save_market_pulse(payload: Dict[str, Any]) -> Dict[str, str]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    LATEST_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    with HISTORY_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload) + "\n")
    return {"latest": str(LATEST_PATH), "history": str(HISTORY_PATH)}


def load_latest_market_pulse() -> Optional[Dict[str, Any]]:
    if not LATEST_PATH.exists():
        return None
    try:
        return json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def is_market_pulse_fresh(payload: Optional[Dict[str, Any]] = None, *, max_hours: float = STALE_HOURS) -> bool:
    data = payload or load_latest_market_pulse()
    if not data:
        return False
    try:
        ts = datetime.fromisoformat(str(data.get("generated_at", "")).replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
        if age > max_hours:
            return False
    except Exception:
        return False
    if data.get("market_mood") == "Missing Key Data":
        return False
    return True


def format_market_pulse_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "📊 MARKET PULSE (rules-only · research context)",
        f"   Mood: {payload.get('market_mood')} · Risk: {payload.get('risk_mode')} · Label: {payload.get('final_label')}",
        f"   Generated: {payload.get('generated_at')}",
        "",
    ]
    for gkey, grp in (payload.get("groups") or {}).items():
        label = grp.get("read_label") or "—"
        detail = grp.get("detail") or ""
        hi = ", ".join(grp.get("highlights") or []) or detail
        lines.append(f"   {grp.get('label') or gkey}: {label}")
        if hi:
            lines.append(f"      {hi}")
    lines.append("")
    lines.append("   What to watch:")
    for w in payload.get("what_to_watch") or []:
        lines.append(f"      • {w}")
    lines.append("")
    lines.append(f"   {payload.get('disclaimer')}")
    return "\n".join(lines)


def run_market_pulse_backtest(symbol: str = "SPY", years: int = 3) -> Dict[str, Any]:
    """Simple trend-rule backtest — observed tendency only, not predictive advice."""
    fetcher = YahooDataFetcher(cache_ttl=0)
    period = f"{years}y"
    meta = fetcher.get_data_with_meta(symbol.upper(), period=period, interval="1d")
    df = meta.dataframe
    if df.empty or len(df) < 220:
        return {
            "symbol": symbol.upper(),
            "status": "insufficient_data",
            "message": "Not enough history for backtest-light",
            "caveats": [
                "Observed historical tendency only — not predictive",
                "No transaction costs, slippage, or survivorship adjustment",
                "Research context — manual validation required",
            ],
        }

    close = df["Close"].astype(float)
    ma20 = close.rolling(20).mean()
    ma50 = close.rolling(50).mean()
    fwd1 = close.pct_change(1).shift(-1)
    fwd5 = close.pct_change(5).shift(-5)

    bullish = (close > ma20) & (ma20 > ma50)
    bearish = (close < ma20) & (ma20 < ma50)

    def _stats(mask: pd.Series, fwd: pd.Series) -> Dict[str, Any]:
        valid = mask & fwd.notna()
        n = int(valid.sum())
        if n == 0:
            return {"n": 0, "avg_return_pct": None, "win_rate_pct": None}
        rets = fwd[valid]
        return {
            "n": n,
            "avg_return_pct": round(float(rets.mean()) * 100, 3),
            "win_rate_pct": round(float((rets > 0).mean()) * 100, 1),
        }

    result = {
        "symbol": symbol.upper(),
        "status": "ok",
        "years": years,
        "rule": "bullish when close > MA20 > MA50; bearish when close < MA20 < MA50",
        "bullish_signal": {
            "forward_1d": _stats(bullish, fwd1),
            "forward_5d": _stats(bullish, fwd5),
        },
        "bearish_signal": {
            "forward_1d": _stats(bearish, fwd1),
            "forward_5d": _stats(bearish, fwd5),
        },
        "caveats": [
            "Observed historical tendency only — not predictive",
            "Past alignment does not guarantee future outcomes",
            "No transaction costs or slippage modeled",
            "Research context — not trade advice",
        ],
        "source": meta.source,
    }
    return result


def format_backtest_console(report: Dict[str, Any]) -> str:
    if report.get("status") != "ok":
        return f"⚠️  Backtest-light: {report.get('message') or report.get('status')}"
    bull1 = report["bullish_signal"]["forward_1d"]
    bull5 = report["bullish_signal"]["forward_5d"]
    bear1 = report["bearish_signal"]["forward_1d"]
    bear5 = report["bearish_signal"]["forward_5d"]
    lines = [
        "",
        f"📈 MARKET PULSE BACKTEST-LIGHT — {report['symbol']} ({report['years']}y)",
        f"   Rule: {report['rule']}",
        "",
        f"   Bullish alignment → 1d avg {bull1.get('avg_return_pct')}% (n={bull1.get('n')}, win {bull1.get('win_rate_pct')}%)",
        f"   Bullish alignment → 5d avg {bull5.get('avg_return_pct')}% (n={bull5.get('n')}, win {bull5.get('win_rate_pct')}%)",
        f"   Bearish alignment → 1d avg {bear1.get('avg_return_pct')}% (n={bear1.get('n')}, win {bear1.get('win_rate_pct')}%)",
        f"   Bearish alignment → 5d avg {bear5.get('avg_return_pct')}% (n={bear5.get('n')}, win {bear5.get('win_rate_pct')}%)",
        "",
        "   Caveats:",
    ]
    for c in report.get("caveats") or []:
        lines.append(f"      • {c}")
    return "\n".join(lines)


def contains_forbidden_language(text: str) -> List[str]:
    lower = text.lower()
    return [p for p in FORBIDDEN_PHRASES if p in lower]
