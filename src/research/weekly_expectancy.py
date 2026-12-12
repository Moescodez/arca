"""
Weekly price expectancy — research scenario bands (not trading signals).

Combines local OHLCV volatility, technical bias, fundamentals tilt, and
risk-plan structure levels into a 5-session forward scenario chart.
Rules-only AI supervisor validates alignment; optional LLM polish when enabled.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

RESEARCH_DISCLAIMER = (
    "Research scenario only — not a price forecast or trade instruction. "
    "Scenarios derive from cached technicals, fundamentals, and risk-plan levels."
)
TRADING_DAYS = 5
FORBIDDEN = ("buy now", "sell now", "must enter", "guaranteed profit", "place order")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        f = float(v)
        if math.isnan(f) or f <= 0:
            return None
        return f
    except (TypeError, ValueError):
        return None


def _bias_from_record(rec: Dict[str, Any]) -> Tuple[float, str]:
    """Return (-1..1 bias score, label)."""
    tech = (rec.get("analyst_reports") or {}).get("technical") or {}
    raw = (
        tech.get("technical_bias")
        or rec.get("trade_bias")
        or rec.get("setup_bias")
        or ""
    ).lower()
    if any(x in raw for x in ("long", "bull")):
        return 0.65, "bullish"
    if any(x in raw for x in ("short", "bear")):
        return -0.65, "bearish"
    grade = str(rec.get("setup_label") or tech.get("technical_grade") or "").upper()
    if grade in ("A+", "A", "B"):
        return 0.35, "mildly_bullish"
    if grade in ("D",):
        return -0.35, "mildly_bearish"
    return 0.0, "neutral"


def _fundamental_tilt(rec: Dict[str, Any], export_label: Optional[str] = None) -> Tuple[float, str]:
    fund = (rec.get("analyst_reports") or {}).get("fundamentals") or {}
    label = (
        export_label
        or fund.get("foundation_label")
        or fund.get("fundamentals_label")
        or rec.get("fundamentals_label")
        or ""
    ).lower()
    if any(x in label for x in ("strong", "solid", "favorable", "attractive")):
        return 0.5, "favorable"
    if any(x in label for x in ("weak", "poor", "unfavorable", "caution")):
        return -0.5, "unfavorable"
    if any(x in label for x in ("mixed", "neutral", "fair")):
        return 0.0, "neutral"
    summary = str(fund.get("fundamentals_summary") or "")
    if summary and len(summary) > 20:
        return 0.15, "partial_data"
    return 0.0, "missing"


def _atr_from_df(df: pd.DataFrame, period: int = 14) -> Optional[float]:
    if df is None or len(df) < period + 1:
        return None
    high = df["High"].astype(float).values
    low = df["Low"].astype(float).values
    close = df["Close"].astype(float).values
    tr = np.maximum(high[1:] - low[1:], np.maximum(np.abs(high[1:] - close[:-1]), np.abs(low[1:] - close[:-1])))
    if len(tr) < period:
        return None
    return float(pd.Series(tr).tail(period).mean())


def _load_daily_df(ticker: str) -> Tuple[Optional[pd.DataFrame], str]:
    try:
        from src.data_fetchers.ohlcv_cache import fetch_with_cache

        df, info = fetch_with_cache(ticker, "6mo", "1d", prefer_cache=True, refresh_if_stale=True)
        source = info.get("source") or "cache"
        if df is not None and not df.empty:
            return df, source
    except Exception:
        pass
    return None, "missing"


def _load_atr(ticker: str, df: Optional[pd.DataFrame]) -> Tuple[Optional[float], str]:
    try:
        from src.research.chart_indicators import load_indicators_cache

        ind = load_indicators_cache(ticker, "1D")
        if ind and ind.get("status") == "ok":
            atr = _safe_float((ind.get("volatility") or {}).get("atr_14"))
            if atr:
                return atr, "technicals_cache"
    except Exception:
        pass
    if df is not None and not df.empty:
        atr = _atr_from_df(df)
        if atr:
            return atr, "ohlcv_computed"
    return None, "missing"


def _normalize_risk_levels(
    price: float,
    target: Optional[float],
    invalidation: Optional[float],
    bias: float,
) -> Tuple[Optional[float], Optional[float]]:
    """Fix inverted target/invalidation vs bullish/bearish bias for scenario math."""
    t, inv = target, invalidation
    if t is not None and inv is not None and t < inv:
        t, inv = inv, t
    if bias > 0.1:
        if t is not None and t < price:
            t = None
        if inv is not None and inv > price:
            inv = None
    elif bias < -0.1:
        if t is not None and t > price:
            t = None
        if inv is not None and inv < price:
            inv = None
    return t, inv


def _scenario_paths(
    price: float,
    atr: float,
    *,
    target: Optional[float],
    invalidation: Optional[float],
    bias: float,
    fund_tilt: float,
    days: int = TRADING_DAYS,
) -> Dict[str, Any]:
    """Build bull / base / bear end-of-week levels and daily path points."""
    target, invalidation = _normalize_risk_levels(price, target, invalidation, bias)

    weekly_sigma = atr * math.sqrt(days)
    combined = max(-1.0, min(1.0, bias * 0.6 + fund_tilt * 0.4))
    drift = combined * 0.35 * weekly_sigma

    bull_cap = target if target and target > price else price + weekly_sigma * (0.85 + max(0, combined) * 0.25)
    bear_floor = invalidation if invalidation and invalidation < price else price - weekly_sigma * (0.85 + max(0, -combined) * 0.25)

    base_end = price + drift
    bull_end = min(bull_cap, price + weekly_sigma * (0.55 + max(0, combined) * 0.45))
    bear_end = max(bear_floor, price - weekly_sigma * (0.55 + max(0, -combined) * 0.45))

    if bull_end < base_end:
        bull_end = base_end + atr * 0.15
    if bear_end > base_end:
        bear_end = base_end - atr * 0.15

    dates = pd.bdate_range(start=pd.Timestamp.today().normalize(), periods=days + 1)[1:]
    paths: List[Dict[str, Any]] = []
    for i, dt in enumerate(dates, start=1):
        t = i / days
        paths.append(
            {
                "session": i,
                "date": dt.strftime("%Y-%m-%d"),
                "bull": round(price + (bull_end - price) * t, 4),
                "base": round(price + (base_end - price) * t, 4),
                "bear": round(price + (bear_end - price) * t, 4),
            }
        )

    return {
        "paths": paths,
        "week_end": {
            "bull": round(bull_end, 4),
            "base": round(base_end, 4),
            "bear": round(bear_end, 4),
        },
        "weekly_sigma": round(weekly_sigma, 4),
        "combined_bias": round(combined, 3),
    }


def _supervise_scenario(
    rec: Dict[str, Any],
    *,
    price: Optional[float],
    atr: Optional[float],
    target: Optional[float],
    invalidation: Optional[float],
    tech_label: str,
    fund_label: str,
    bias: float,
    fund_tilt: float,
) -> Dict[str, Any]:
    checks: List[str] = []
    missing: List[str] = []

    if not price:
        missing.append("current_price")
    if not atr:
        missing.append("atr_volatility")
    if not target:
        missing.append("research_target")
    if not invalidation:
        missing.append("invalidation_level")

    if missing:
        checks.append(f"Partial inputs: {', '.join(missing)}")

    alignment = "INSUFFICIENT"
    if price and (atr or (target and invalidation)):
        same_sign = (bias > 0.1 and fund_tilt >= 0) or (bias < -0.1 and fund_tilt <= 0) or abs(bias) <= 0.1
        conflict = (bias > 0.2 and fund_tilt < -0.2) or (bias < -0.2 and fund_tilt > 0.2)
        if conflict:
            alignment = "CONFLICT"
            checks.append("Technical bias and fundamental tilt point in opposite directions")
        elif same_sign and target and invalidation:
            alignment = "ALIGNED"
            checks.append("Technical, fundamental, and risk-plan levels are directionally consistent")
        else:
            alignment = "MIXED"
            checks.append("Some dimensions agree; manual review recommended")

    if target and price and target < price and bias > 0.1:
        checks.append("Bullish technical bias but research target is below current price — review target source")
    if invalidation and price and invalidation > price and bias > 0.1:
        checks.append("Invalidation above price under bullish bias — structure may be inverted")

    confidence = "low"
    if alignment == "ALIGNED" and atr and target and invalidation:
        confidence = "medium"
    elif alignment == "MIXED" and atr:
        confidence = "low"
    elif alignment == "INSUFFICIENT":
        confidence = "low"

    summary_lines = [
        f"Weekly scenario supervisor ({rec.get('ticker', '').upper() or 'TICKER'}) — rules-only, research-only.",
        f"Alignment: {alignment} (confidence: {confidence}).",
        f"Technical structure: {tech_label}.",
        f"Fundamental tilt: {fund_label}.",
    ]
    if checks:
        summary_lines.append("Checks: " + "; ".join(checks[:5]))

    summary = "\n".join(summary_lines)
    low = summary.lower()
    if any(b in low for b in FORBIDDEN):
        summary = summary.replace("buy", "structure-up").replace("sell", "structure-down")

    bullets = [c for c in checks if c]
    if not bullets and alignment != "INSUFFICIENT":
        bullets.append(f"Structure read: {tech_label.replace('_', ' ')}")
        bullets.append(f"Fundamental tilt: {fund_label.replace('_', ' ')}")

    headlines = {
        "ALIGNED": "Technicals, fundamentals, and risk levels agree on direction.",
        "MIXED": "Mixed signals — scenario band is wider until evidence aligns.",
        "CONFLICT": "Technical and fundamental views conflict — treat band as stress-test only.",
        "INSUFFICIENT": "More desk data needed before a reliable week-ahead band.",
    }

    mode = "rules_only"
    try:
        from src.ai.provider_registry import is_llm_enabled

        if is_llm_enabled():
            mode = "rules_primary_llm_available"
            summary += "\n\nLLM available — scenario remains rules-derived; use AI Thesis tab for narrative polish."
    except Exception:
        pass

    return {
        "mode": mode,
        "verdict": alignment,
        "confidence": confidence,
        "headline": headlines.get(alignment, headlines["INSUFFICIENT"]),
        "bullets": bullets[:6],
        "summary": summary,
        "checks": checks,
        "missing_inputs": missing,
        "technical_bias_label": tech_label,
        "fundamental_tilt_label": fund_label,
        "manual_review_required": True,
        "research_only": True,
        "generated_at": _now(),
    }


def _pct_change(from_price: float, to_price: float) -> float:
    if not from_price:
        return 0.0
    return round((to_price / from_price - 1) * 100, 2)


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.1f}%"


def _build_display(
    *,
    price: Optional[float],
    week_end: Optional[Dict[str, float]],
    range_pct: Optional[Dict[str, float]],
    tech_label: str,
    fund_label: str,
    supervisor: Dict[str, Any],
) -> Dict[str, Any]:
    scenarios: List[Dict[str, Any]] = []
    if price and week_end:
        for key, label, tone in (
            ("bear", "Bear band", "block"),
            ("base", "Base case", "info"),
            ("bull", "Bull band", "ok"),
        ):
            lvl = week_end.get(key)
            if lvl is None:
                continue
            pct = _pct_change(price, lvl)
            scenarios.append(
                {
                    "key": key,
                    "label": label,
                    "price": round(lvl, 2),
                    "pct_change": pct,
                    "pct_label": _fmt_pct(pct),
                    "tone": tone,
                }
            )

    low = range_pct.get("low") if range_pct else None
    high = range_pct.get("high") if range_pct else None
    range_label = f"{_fmt_pct(low)} to {_fmt_pct(high)}" if low is not None and high is not None else "—"

    return {
        "headline": supervisor.get("headline") or "Week-ahead research scenario",
        "subheadline": (
            f"5-session band from {tech_label.replace('_', ' ')} structure "
            f"and {fund_label.replace('_', ' ')} fundamentals"
        ),
        "range_label": range_label,
        "current_price_label": f"${price:.2f}" if price else "—",
        "scenarios": scenarios,
        "supervisor_bullets": supervisor.get("bullets") or [],
    }


def compute_weekly_expectancy(
    ticker: str,
    record: Dict[str, Any],
    *,
    risk_plan: Optional[Dict[str, Any]] = None,
    fundamentals_label: Optional[str] = None,
    df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Build weekly research scenario payload from desk artifacts."""
    sym = ticker.upper().strip()
    rec = record or {}
    rp = risk_plan or rec.get("risk_plan") or {}

    price = _safe_float(rp.get("current_price") or rec.get("current_price"))
    target = _safe_float(rp.get("target_price") or rp.get("target"))
    invalidation = _safe_float(rp.get("invalidation_price") or rp.get("invalidation"))

    ohlcv_df, ohlcv_source = (df, "provided") if df is not None and not df.empty else _load_daily_df(sym)
    atr, atr_source = _load_atr(sym, ohlcv_df)

    bias, tech_label = _bias_from_record(rec)
    fund_tilt, fund_label = _fundamental_tilt(rec, fundamentals_label)

    status = "missing"
    scenario: Optional[Dict[str, Any]] = None
    if price and atr:
        scenario = _scenario_paths(
            price,
            atr,
            target=target,
            invalidation=invalidation,
            bias=bias,
            fund_tilt=fund_tilt,
        )
        status = "ok" if target and invalidation else "partial"
    elif price and target and invalidation:
        atr_proxy = abs(price - invalidation) / 3.0
        scenario = _scenario_paths(
            price,
            max(atr_proxy, price * 0.005),
            target=target,
            invalidation=invalidation,
            bias=bias,
            fund_tilt=fund_tilt,
        )
        status = "partial"

    supervisor = _supervise_scenario(
        rec,
        price=price,
        atr=atr,
        target=target,
        invalidation=invalidation,
        tech_label=tech_label,
        fund_label=fund_label,
        bias=bias,
        fund_tilt=fund_tilt,
    )

    tech_summary = (
        (rec.get("analyst_reports") or {}).get("technical") or {}
    ).get("technical_summary") or rec.get("technical_summary")
    fund = (rec.get("analyst_reports") or {}).get("fundamentals") or {}
    fund_summary = fund.get("fundamentals_summary") or ""

    payload: Dict[str, Any] = {
        "ticker": sym,
        "source_status": status,
        "horizon_sessions": TRADING_DAYS,
        "current_price": price,
        "research_target": target,
        "invalidation_level": invalidation,
        "atr_14": round(atr, 4) if atr else None,
        "evaluation": {
            "technical_bias": tech_label,
            "fundamental_tilt": fund_label,
            "technical_summary": (tech_summary or "")[:400] or None,
            "fundamental_summary": (fund_summary or "")[:400] or None,
            "alignment_label": supervisor["verdict"],
        },
        "supervisor": supervisor,
        "scenario": scenario,
        "inputs_used": {
            "ohlcv_source": ohlcv_source,
            "atr_source": atr_source,
            "target_source": rp.get("target_source"),
            "invalidation_source": rp.get("invalidation_source"),
        },
        "disclaimer": RESEARCH_DISCLAIMER,
        "research_only": True,
        "refresh_command": f"python main.py weekly-expectancy --ticker {sym}",
        "generated_at": _now(),
    }

    if scenario:
        we = scenario["week_end"]
        payload["week_end_prices"] = we
        range_pct = {
            "low": round((we["bear"] / price - 1) * 100, 2) if price else None,
            "high": round((we["bull"] / price - 1) * 100, 2) if price else None,
        }
        payload["weekly_range_pct"] = range_pct
        payload["display"] = _build_display(
            price=price,
            week_end=we,
            range_pct=range_pct,
            tech_label=tech_label,
            fund_label=fund_label,
            supervisor=supervisor,
        )

    try:
        from src.research.scenario_history import append_scenario_snapshot, scenario_history_summary

        append_scenario_snapshot(sym, payload)
        payload["scenario_history"] = scenario_history_summary(sym)
    except Exception:
        pass

    return payload
