"""Structured analyst network — rules-only desk evaluations (multi-ticker)."""

from __future__ import annotations

import logging
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.ticker_data import company_dir, resolve_instrument_type
from src.utils.atomic_json import atomic_write_json

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
EVALUATIONS_FILENAME = "analyst_evaluations.json"
HIGH_CONVICTION_SCORE = 7.5     # a research signal needs a tracking score above this, with volume Confirmed
MAX_SIGNAL_BAR_AGE_WEEKDAYS = 1  # inputs may lag the last completed weekday session by one weekday (a holiday), no more

MEGA_CAP_SYMBOLS = {"MSFT", "AAPL", "NVDA", "AMZN", "META"}
PROXIMITY_PCT = 0.015
DRY_VOLUME_RVOL = 0.85
CONFIRMED_VOLUME_RVOL = 1.05


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_ticker(ticker: str) -> str:
    sym = str(ticker or "").strip().upper()
    if sym.startswith("$"):
        sym = sym[1:]
    return sym


def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None:
            return None
        return float(val)
    except (TypeError, ValueError):
        return None


def _reference_date() -> date:
    return datetime.now(timezone.utc).date()


def _sma_bias(close: Optional[float], sma: Optional[float]) -> str:
    if close is None or sma is None:
        return "NEUTRAL"
    if close > sma * 1.002:
        return "BULLISH"
    if close < sma * 0.998:
        return "BEARISH"
    return "NEUTRAL"


def _tier_label(bias: str) -> str:
    return {
        "BULLISH": "bullish",
        "BEARISH": "bearish",
        "NEUTRAL": "neutral / consolidating",
    }.get(bias, "unclear")


def _murphy_trend_hierarchy(market_data: dict) -> dict:
    close = _safe_float(market_data.get("last_close"))
    sma20 = _safe_float(market_data.get("sma_20"))
    sma50 = _safe_float(market_data.get("sma_50"))
    sma200 = _safe_float(market_data.get("sma_200"))

    primary_bias = _sma_bias(close, sma200)
    secondary_bias = _sma_bias(close, sma50)
    minor_bias = _sma_bias(close, sma20)

    parts: List[str] = [f"Primary {primary_bias}"]
    if secondary_bias != primary_bias and secondary_bias != "NEUTRAL":
        if primary_bias == "BULLISH" and secondary_bias == "BEARISH":
            parts.append("Secondary correction underway")
        elif primary_bias == "BEARISH" and secondary_bias == "BULLISH":
            parts.append("Secondary bounce underway")
        else:
            parts.append(f"Secondary {_tier_label(secondary_bias)}")
    elif secondary_bias == "NEUTRAL":
        parts.append("Secondary consolidating")
    else:
        parts.append(f"Secondary {_tier_label(secondary_bias)}")

    if minor_bias != secondary_bias:
        parts.append(f"Minor {_tier_label(minor_bias)}")

    return {
        "primary": {"sma": 200, "bias": primary_bias, "sma_value": sma200},
        "secondary": {"sma": 50, "bias": secondary_bias, "sma_value": sma50},
        "minor": {"sma": 20, "bias": minor_bias, "sma_value": sma20},
        "summary": ", ".join(parts),
    }


def _volume_confirmation(market_data: dict, trend_signal: str) -> dict:
    volume = market_data.get("volume")
    avg_volume = _safe_float(market_data.get("avg_volume_20d"))
    rvol = _safe_float(market_data.get("rvol"))

    if volume is None or avg_volume is None:
        return {
            "status": "Neutral",
            "rvol": rvol,
            "detail": "Volume data incomplete — confirmation unavailable.",
        }

    if rvol is None and avg_volume > 0:
        rvol = round(float(volume) / avg_volume, 2)

    trend = (trend_signal or "CONSOLIDATING").upper()
    dry = rvol is not None and rvol < DRY_VOLUME_RVOL
    expanding = rvol is not None and rvol >= CONFIRMED_VOLUME_RVOL

    if trend == "BULLISH":
        if expanding:
            status, detail = "Confirmed", "Volume expands with bullish trend — participation supports move."
        elif dry:
            status, detail = "Divergence/Warning", "Price trend bullish but volume is dry vs 20-day average."
        else:
            status, detail = "Neutral", "Volume neither confirms nor diverges strongly."
    elif trend == "BEARISH":
        if expanding:
            status, detail = "Confirmed", "Volume expands with bearish trend — distribution pressure noted."
        elif dry:
            status, detail = "Divergence/Warning", "Price trend bearish but volume is dry — move may lack conviction."
        else:
            status, detail = "Neutral", "Volume neither confirms nor diverges strongly."
    else:
        if dry:
            status, detail = "Divergence/Warning", "Consolidation with below-average volume."
        elif expanding:
            status, detail = "Confirmed", "Volume expansion during consolidation — watch for breakout direction."
        else:
            status, detail = "Neutral", "Volume near 20-day average during consolidation."

    return {"status": status, "rvol": rvol, "detail": detail}


def _trap_alert(
    *,
    proximity_status: str,
    rsi: Optional[float],
    rvol: Optional[float],
    trend_signal: str,
) -> dict:
    dry = rvol is not None and rvol < DRY_VOLUME_RVOL
    overbought = rsi is not None and rsi > 70
    oversold = rsi is not None and rsi < 30

    bull_trap = proximity_status == "NEAR_RESISTANCE" and (overbought or dry)
    bear_trap = proximity_status == "NEAR_SUPPORT" and (oversold or dry)

    flagged = bull_trap or bear_trap
    details: List[str] = []
    if bull_trap:
        details.append("Bull trap risk: price near resistance with overbought RSI or dry volume.")
    if bear_trap:
        details.append("Bear trap risk: price near support with oversold RSI or dry volume.")
    if not details:
        details.append("No Murphy reversal/trap pattern flagged at current levels.")

    return {
        "bull_trap": bull_trap,
        "bear_trap": bear_trap,
        "flagged": flagged,
        "detail": " ".join(details),
        "context_trend": trend_signal,
    }


class TickerTechnicalAnalyst:
    """Technical desk — RSI, S/R proximity, Murphy trend hierarchy, volume, traps."""

    def analyze(self, state: dict) -> dict:
        missing: List[str] = []
        market_data = state.get("market_data") or {}
        support_resistance = state.get("support_resistance") or {}
        trend = state.get("trend") or {}

        rsi = _safe_float(market_data.get("rsi_14"))
        if rsi is None:
            missing.append("market_data.rsi_14")
            rsi_status = "NEUTRAL"
        elif rsi < 30:
            rsi_status = "OVERSOLD"
        elif rsi > 70:
            rsi_status = "OVERBOUGHT"
        else:
            rsi_status = "NEUTRAL"

        close = _safe_float(market_data.get("last_close"))
        supports = support_resistance.get("supports") or []
        resistances = support_resistance.get("resistances") or []

        proximity_status = "MID_RANGE"
        if close is not None:
            if supports:
                min_support_dist = min(abs(close - (_safe_float(s) or close)) / close for s in supports)
                if min_support_dist <= PROXIMITY_PCT:
                    proximity_status = "NEAR_SUPPORT"
            if proximity_status == "MID_RANGE" and resistances:
                min_resist_dist = min(abs(close - (_safe_float(r) or close)) / close for r in resistances)
                if min_resist_dist <= PROXIMITY_PCT:
                    proximity_status = "NEAR_RESISTANCE"
        else:
            missing.append("market_data.last_close")

        trend_signal = trend.get("classification")
        if not trend_signal:
            missing.append("trend.classification")
            trend_signal = "CONSOLIDATING"

        volume = market_data.get("volume")
        avg_volume = _safe_float(market_data.get("avg_volume_20d"))
        rvol = _safe_float(market_data.get("rvol"))
        if volume is None:
            missing.append("market_data.volume")
        if avg_volume is None:
            missing.append("market_data.avg_volume_20d")

        murphy_trend = _murphy_trend_hierarchy(market_data)
        volume_confirmation = _volume_confirmation(market_data, str(trend_signal))
        trap_alert = _trap_alert(
            proximity_status=proximity_status,
            rsi=rsi,
            rvol=rvol,
            trend_signal=str(trend_signal),
        )

        confidence = "High"
        if volume is None or avg_volume is None:
            confidence = "Medium"
        elif volume_confirmation.get("status") == "Divergence/Warning":
            confidence = "Medium"
        if trap_alert.get("flagged"):
            confidence = "Medium"

        return {
            "rsi_status": rsi_status,
            "proximity_status": proximity_status,
            "trend_signal": trend_signal,
            "murphy_trend_hierarchy": murphy_trend,
            "volume_confirmation": volume_confirmation,
            "trap_alert": trap_alert,
            "confidence_level": confidence,
            "missing_fields": missing,
        }


class TickerMacroAnalyst:
    """Macro desk — volatility regime, yield impact, risk bias."""

    def analyze(self, state: dict) -> dict:
        missing: List[str] = []
        macro = state.get("macro") or {}

        vix = _safe_float(macro.get("vix"))
        tnx = _safe_float(macro.get("tnx"))

        if vix is None:
            missing.append("macro.vix")
            vix = 20.0
        if tnx is None:
            missing.append("macro.tnx")
            tnx = 4.0

        if vix < 15:
            volatility_regime = "LOW_VOLATILITY"
        elif vix <= 25:
            volatility_regime = "ELEVATED"
        else:
            volatility_regime = "HIGH_ALERT"

        if tnx > 4.5:
            yield_impact = "DRAG_ON_TECH"
        elif tnx < 3.5:
            yield_impact = "FAVORABLE"
        else:
            yield_impact = "NEUTRAL"

        if vix < 15 and tnx < 4.5:
            macro_bias = "RISK_ON"
        elif vix > 25:
            macro_bias = "RISK_OFF"
        else:
            macro_bias = "NEUTRAL"

        return {
            "volatility_regime": volatility_regime,
            "yield_impact": yield_impact,
            "macro_bias": macro_bias,
            "confidence_level": "High",
            "missing_fields": missing,
        }


class TickerHoldingsAnalyst:
    """Holdings desk — mega-cap concentration and sector tilt (ETF-aware)."""

    def analyze(self, state: dict) -> dict:
        missing: List[str] = []
        holdings_block = state.get("holdings") or {}
        top_holdings = holdings_block.get("top_holdings") or []
        ticker = str(state.get("ticker") or "").upper()
        is_etf = resolve_instrument_type(ticker, state) == "ETF"

        if not top_holdings:
            if is_etf:
                missing.append("holdings.top_holdings")
            return {
                "mega_cap_weight_sum": 0.0,
                "concentration_risk": "N/A",
                "primary_sector": "Unknown",
                "confidence_level": "Low",
                "missing_fields": missing,
                "note": f"No ETF holdings on file for {ticker}." if is_etf else f"Holdings desk N/A for {ticker} (single-name equity).",
            }

        mega_cap_weight_sum = 0.0
        for row in top_holdings:
            sym = str(row.get("symbol", "")).upper()
            if sym in MEGA_CAP_SYMBOLS:
                weight = _safe_float(row.get("weight_pct"))
                if weight is not None:
                    mega_cap_weight_sum += weight

        mega_cap_weight_sum = round(mega_cap_weight_sum, 2)
        concentration_risk = "HIGH" if mega_cap_weight_sum > 30 else "MODERATE"

        return {
            "mega_cap_weight_sum": mega_cap_weight_sum,
            "concentration_risk": concentration_risk,
            "primary_sector": "Technology",
            "confidence_level": "High",
            "missing_fields": missing,
        }


class TickerCatalystAnalyst:
    """Report unavailable calendar evidence until a sourced calendar is connected."""

    def analyze(self, state: dict) -> dict:
        return {
            "upcoming_events": [],
            "event_risk_level": "UNKNOWN",
            "confidence_level": "Low",
            "missing_fields": ["catalyst.verified_event_calendar"],
            "source_status": "missing",
            "note": "No verified event calendar is connected. Missing events do not imply low event risk.",
        }


class TickerRiskAnalyst:
    """Risk desk — downside/upside targets and reward-to-risk profile."""

    def analyze(self, state: dict) -> dict:
        missing: List[str] = []
        market_data = state.get("market_data") or {}
        support_resistance = state.get("support_resistance") or {}

        close = _safe_float(market_data.get("last_close"))
        if close is None:
            missing.append("market_data.last_close")
            close = 0.0

        supports = [_safe_float(s) for s in (support_resistance.get("supports") or [])]
        resistances = [_safe_float(r) for r in (support_resistance.get("resistances") or [])]
        supports = [s for s in supports if s is not None]
        resistances = [r for r in resistances if r is not None]

        if not supports:
            missing.append("support_resistance.supports")
        if not resistances:
            missing.append("support_resistance.resistances")

        below = [s for s in supports if s < close]
        above = [r for r in resistances if r > close]

        downside_target = round(max(below), 2) if below else None
        upside_target = round(min(above), 2) if above else None

        risk = close - downside_target if downside_target is not None else None
        reward = upside_target - close if upside_target is not None else None

        if risk is not None and risk > 0 and reward is not None:
            reward_to_risk_ratio = round(reward / risk, 2)
        else:
            reward_to_risk_ratio = None
            if downside_target is None:
                missing.append("risk.downside_target")
            if upside_target is None:
                missing.append("risk.upside_target")

        risk_profile = "AGGRESSIVE"
        if reward_to_risk_ratio is not None and reward_to_risk_ratio >= 2.0:
            risk_profile = "CONSERVATIVE"

        return {
            "downside_target": downside_target,
            "upside_target": upside_target,
            "reward_to_risk_ratio": reward_to_risk_ratio,
            "risk_profile": risk_profile,
            "confidence_level": "High",
            "missing_fields": missing,
        }


class TickerFinalThesisAnalyst:
    """Final synthesis desk — composite tracking score and research narrative."""

    def analyze(self, evaluations: dict) -> dict:
        missing: List[str] = []
        technical = evaluations.get("technical") or {}
        macro = evaluations.get("macro") or {}
        risk = evaluations.get("risk") or {}
        ticker = str(evaluations.get("ticker") or "TICKER").upper()

        missing.extend(technical.get("missing_fields") or [])
        missing.extend(macro.get("missing_fields") or [])
        missing.extend(risk.get("missing_fields") or [])
        missing.extend((evaluations.get("catalyst") or {}).get("missing_fields") or [])

        score = 5.0

        trend_signal = technical.get("trend_signal")
        if trend_signal == "BULLISH":
            score += 1.5
        elif trend_signal == "BEARISH":
            score -= 1.5
        else:
            missing.append("thesis.trend_signal")

        macro_bias = macro.get("macro_bias")
        if macro_bias == "RISK_ON":
            score += 1.0
        elif macro_bias == "RISK_OFF":
            score -= 1.0

        rr = _safe_float(risk.get("reward_to_risk_ratio"))
        if rr is not None and rr >= 2.0:
            score += 1.0
        elif rr is None:
            missing.append("thesis.reward_to_risk_ratio")

        rsi_status = technical.get("rsi_status")
        if rsi_status == "OVERSOLD":
            score += 0.5
        elif rsi_status == "OVERBOUGHT":
            score -= 0.5

        vol_conf = (technical.get("volume_confirmation") or {}).get("status")
        if vol_conf == "Confirmed":
            score += 0.25
        elif vol_conf == "Divergence/Warning":
            score -= 0.25

        trap = technical.get("trap_alert") or {}
        if trap.get("bull_trap"):
            score -= 0.5
        if trap.get("bear_trap"):
            score += 0.25

        tracking_score = round(max(1.0, min(10.0, score)), 1)

        if tracking_score > 6:
            overall_bias = "BULLISH"
        elif tracking_score < 4:
            overall_bias = "BEARISH"
        else:
            overall_bias = "NEUTRAL"

        vol_regime = macro.get("volatility_regime", "unknown")
        conc = (evaluations.get("holdings") or {}).get("concentration_risk", "unknown")
        event_risk = (evaluations.get("catalyst") or {}).get("event_risk_level", "unknown")
        murphy_summary = (technical.get("murphy_trend_hierarchy") or {}).get("summary", "")
        is_etf = str(evaluations.get("instrument_type") or "").upper() == "ETF"

        narrative = (
            f"{ticker} research synthesis scores {tracking_score}/10 with a {overall_bias.lower()} structural bias, "
            f"reflecting {trend_signal or 'unclear'} trend alignment, {macro_bias or 'neutral'} macro posture, "
            f"and {vol_regime.replace('_', ' ').lower()} volatility context. "
            f"Murphy hierarchy: {murphy_summary or 'unavailable'}. "
        )
        if is_etf:
            narrative += (
                f"Mega-cap concentration is {str(conc).lower()} and near-term catalyst risk is {event_risk.lower()}, "
                f"informing monitoring priorities rather than directional commitments."
            )
        else:
            narrative += (
                f"Near-term catalyst risk is {event_risk.lower()}, "
                f"informing monitoring priorities rather than directional commitments."
            )

        confidence_levels = [
            (evaluations.get("technical") or {}).get("confidence_level"),
            (evaluations.get("macro") or {}).get("confidence_level"),
            (evaluations.get("holdings") or {}).get("confidence_level"),
            (evaluations.get("catalyst") or {}).get("confidence_level"),
            (evaluations.get("risk") or {}).get("confidence_level"),
        ]
        low_count = sum(1 for c in confidence_levels if c == "Low")
        medium_count = sum(1 for c in confidence_levels if c == "Medium")
        if low_count >= 2 or len(missing) >= 4:
            confidence_level = "Low"
        elif medium_count >= 3 or missing:
            confidence_level = "Medium"
        else:
            confidence_level = "High"

        return {
            "tracking_score": tracking_score,
            "overall_bias": overall_bias,
            "narrative": narrative,
            "missing_fields": sorted(set(missing)),
            "confidence_level": confidence_level,
        }


def run_analyst_network(ticker_or_path: str | Path, state_filepath: str | Path | None = None) -> Dict[str, Any]:
    """Load unified state, run all six analysts, persist evaluations JSON."""
    if state_filepath is None:
        path = Path(ticker_or_path)
        sym = _normalize_ticker(path.parent.name if path.parent.name else "QQQ")
    else:
        path = Path(state_filepath)
        sym = _normalize_ticker(str(ticker_or_path))
    if not path.is_file():
        raise FileNotFoundError(f"Unified state not found: {path}")

    state = json.loads(path.read_text(encoding="utf-8"))
    state_ticker = _normalize_ticker(str(state.get("ticker") or sym))
    instrument_type = resolve_instrument_type(state_ticker, state)

    technical = TickerTechnicalAnalyst().analyze(state)
    macro = TickerMacroAnalyst().analyze(state)
    holdings = TickerHoldingsAnalyst().analyze(state)
    catalyst = TickerCatalystAnalyst().analyze(state)
    risk = TickerRiskAnalyst().analyze(state)

    partial = {
        "ticker": state_ticker,
        "instrument_type": instrument_type,
        "technical": technical,
        "macro": macro,
        "holdings": holdings,
        "catalyst": catalyst,
        "risk": risk,
    }
    final_thesis = TickerFinalThesisAnalyst().analyze(partial)

    evaluations: Dict[str, Any] = {
        "ticker": state_ticker,
        "instrument_type": instrument_type,
        "generated_at": _now_iso(),
        "source_state": str(path),
        "technical": technical,
        "macro": macro,
        "holdings": holdings,
        "catalyst": catalyst,
        "risk": risk,
        "final_thesis": final_thesis,
    }

    output_dir = path.parent if path.parent.is_dir() else company_dir(state_ticker)
    output_path = output_dir / EVALUATIONS_FILENAME
    atomic_write_json(output_path, evaluations, indent=2, sort_keys=False, trailing_newline=True)
    print(f"✅ Analyst evaluations saved → {output_path}")

    _maybe_send_high_conviction_alert(evaluations, price=(state.get("trend") or {}).get("close"),
                                      bar_date=(state.get("market_data") or {}).get("last_bar_date"))

    try:
        from src.research.board_sync import sync_ticker_pipeline_to_board

        sync_result = sync_ticker_pipeline_to_board(state_ticker, evaluations, unified_state=state)
        evaluations["board_sync"] = sync_result
        if sync_result.get("status") == "ok":
            print(
                f"✅ Research board synced → {sync_result.get('board_registry_path')} "
                f"({sync_result.get('overall_bias')} · {sync_result.get('tracking_score')}/10)"
            )
    except Exception as exc:
        logger.warning("Research board sync failed for %s: %s", state_ticker, exc)
        evaluations["board_sync"] = {"status": "error", "error": str(exc)}

    evaluations["output_path"] = str(output_path)
    return evaluations


def signal_inputs_check(price: Any, bar_date: Any, now: Optional[datetime] = None) -> Optional[str]:
    """Reject missing or stale inputs before any research signal can be issued (owner-approved 2026-11-12).

    Returns None when the inputs are usable, otherwise the decision to record: "invalid_inputs" for a missing or
    non-positive price, "stale_inputs" for a missing market-data bar date or one more than
    MAX_SIGNAL_BAR_AGE_WEEKDAYS weekdays older than the last completed weekday session (16:00 ET).
    """
    import numpy as np
    from zoneinfo import ZoneInfo

    try:
        if price is None or float(price) <= 0:
            return "invalid_inputs"
    except (TypeError, ValueError):
        return "invalid_inputs"
    day = str(bar_date or "")[:10]
    if len(day) != 10:
        return "stale_inputs"
    et = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    last = et.date() if et.hour >= 16 else et.date() - timedelta(days=1)
    while last.weekday() >= 5:
        last -= timedelta(days=1)
    try:
        age = int(np.busday_count(day, last.isoformat()))
    except ValueError:
        return "stale_inputs"
    return "stale_inputs" if age > MAX_SIGNAL_BAR_AGE_WEEKDAYS else None


def _maybe_send_high_conviction_alert(evaluations: Dict[str, Any], price: Any = None, bar_date: Any = None,
                                      now: Optional[datetime] = None) -> None:
    """Fire optional alert when tracking score and volume confirmation thresholds are met.

    Every evaluation is logged with its decision (src/utils/alert_manager.record_signal_decision), so a quiet
    channel can be told apart from a broken one, and sent signals can be scored later. Missing or stale inputs are
    rejected first (signal_inputs_check), whatever the score.
    """
    try:
        from src.utils.alert_manager import record_signal_decision, send_high_conviction_alert

        final = evaluations.get("final_thesis") or {}
        technical = evaluations.get("technical") or {}
        tracking_score = final.get("tracking_score")
        vol_conf = (technical.get("volume_confirmation") or {}).get("status")
        try:
            last_close = float(price) if price is not None else None
        except (TypeError, ValueError):
            last_close = None
        base = {"ticker": str(evaluations.get("ticker") or "").upper(), "score": tracking_score,
                "overall_bias": final.get("overall_bias"), "volume_status": vol_conf, "price_at_signal": last_close,
                "rule": f"tracking_score > {HIGH_CONVICTION_SCORE} and volume Confirmed"}

        base["market_data_bar_date"] = str(bar_date)[:10] if bar_date else None
        rejected = signal_inputs_check(price, bar_date, now)
        if rejected:
            record_signal_decision({**base, "decision": rejected})
            return
        if tracking_score is None or float(tracking_score) <= HIGH_CONVICTION_SCORE:
            record_signal_decision({**base, "decision": "below_threshold"})
            return
        if vol_conf != "Confirmed":
            record_signal_decision({**base, "decision": "volume_not_confirmed"})
            return

        macro = evaluations.get("macro") or {}
        murphy = (technical.get("murphy_trend_hierarchy") or {}).get("summary", "")

        send_high_conviction_alert(
            ticker=str(evaluations.get("ticker") or ""),
            score=float(tracking_score),
            narrative=str(final.get("narrative") or ""),
            volume_status=str(vol_conf),
            overall_bias=str(final.get("overall_bias") or ""),
            extra={
                "murphy_summary": murphy,
                "volatility_regime": macro.get("volatility_regime"),
            },
            price=last_close,
        )
    except Exception as exc:
        logger.warning("High-conviction alert hook failed: %s", exc)


# Backward-compatible aliases
QQQTechnicalAnalyst = TickerTechnicalAnalyst
QQQMacroAnalyst = TickerMacroAnalyst
QQQHoldingsAnalyst = TickerHoldingsAnalyst
QQQCatalystAnalyst = TickerCatalystAnalyst
QQQRiskAnalyst = TickerRiskAnalyst
QQQFinalThesisAnalyst = TickerFinalThesisAnalyst
