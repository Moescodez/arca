"""
Phase B — Options opportunity scoring (research-only, no chain fetch, no execution).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from configs.settings import MIN_RR
from src.opportunity.discount_zone import discount_options_bonus, discount_watchlist_bonus
from src.opportunity.tiers import (
    _rr_value,
    is_avoid_weak,
    is_backtest_avoid,
    is_blocked_interesting,
    is_invalidation_too_far,
    is_trade_ready,
    is_watchlist_candidate,
)

OPTIONS_LABELS = (
    "Options Suitable",
    "Needs Chain Check",
    "Stock/ETF Better",
    "Too Risky",
    "Avoid Options",
)

OPTION_STYLES = ("call", "put", "spread", "avoid", "watch")
HOLDING_WINDOWS = ("intraday", "weekly", "swing", "longer")
DIRECTIONS = ("bullish", "bearish", "neutral")


def _clamp(score: float) -> float:
    return round(max(0.0, min(score, 100.0)), 2)


def _atr_pct(record: Dict[str, Any]) -> Optional[float]:
    tf = record.get("technical_features") or {}
    atr = tf.get("atr")
    price = record.get("current_price") or record.get("latest_close")
    if atr is None or not price:
        return None
    try:
        return float(atr) / float(price) * 100.0
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _volume_regime(record: Dict[str, Any]) -> str:
    tf = record.get("technical_features") or {}
    return str(tf.get("volume_regime") or "normal")


def _support_resistance_distance(record: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    price = record.get("current_price") or record.get("latest_close")
    if not price:
        return None, None
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None, None
    levels = record.get("key_levels") or {}
    supports = levels.get("support") or []
    resistances = levels.get("resistance") or []
    dist_support = None
    dist_resistance = None
    if supports:
        nearest = max(float(s) for s in supports if s)
        dist_support = abs(price - nearest) / price * 100.0
    if resistances:
        nearest = min(float(r) for r in resistances if r)
        dist_resistance = abs(nearest - price) / price * 100.0
    return dist_support, dist_resistance


def compute_trade_ready_score(record: Dict[str, Any]) -> float:
    if record.get("risk_status") == "BAD_RISK" or not record.get("trade_allowed"):
        return 0.0
    score = 0.0
    if record.get("data_status") == "OK":
        score += 20.0
    risk = record.get("risk_status")
    if risk == "OK":
        score += 15.0
    elif risk == "WARNING":
        score += 8.0
    if record.get("trade_allowed"):
        score += 20.0
    grade = record.get("setup_label")
    if grade == "A":
        score += 15.0
    elif grade == "B":
        score += 10.0
    if not is_backtest_avoid(record):
        score += 10.0
    rr = _rr_value(record)
    if rr is not None and rr >= MIN_RR:
        score += 10.0
    rp = record.get("risk_plan") or {}
    rr_quality = rp.get("rr_quality") or record.get("rr_quality")
    if rr_quality in ("GOOD", "OK"):
        score += 5.0
    if not is_invalidation_too_far(record):
        score += 5.0
    if is_trade_ready(record):
        score += 10.0
    return _clamp(score)


def compute_watchlist_score(record: Dict[str, Any]) -> float:
    if is_trade_ready(record):
        return _clamp(compute_trade_ready_score(record) * 0.85)
    score = 0.0
    grade = record.get("setup_label")
    if grade == "A":
        score += 25.0
    elif grade == "B":
        score += 20.0
    elif grade == "C":
        score += 12.0
    if record.get("data_status") == "OK":
        score += 15.0
    elif record.get("data_status") == "WARNING":
        score += 8.0
    bias = record.get("trade_bias")
    if bias in ("long", "short"):
        score += 12.0
    if not is_backtest_avoid(record):
        score += 10.0
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label in ("DEPENDABLE", "DEVELOPING", "PROMISING"):
        score += 8.0
    if is_blocked_interesting(record):
        score += 10.0
    if is_watchlist_candidate(record):
        score += 5.0
    if record.get("risk_status") == "BAD_RISK" and grade in ("A", "B"):
        score += 8.0  # interesting but fixable risk
    if is_avoid_weak(record):
        score *= 0.35
    score += discount_watchlist_bonus(record)
    try:
        from src.strategy.company_evaluation import company_watchlist_bonus

        score += company_watchlist_bonus(record)
    except Exception:
        pass
    try:
        from src.strategy.catalyst_intelligence import catalyst_watchlist_bonus

        score += catalyst_watchlist_bonus(record)
    except Exception:
        pass
    try:
        from src.strategy.quartr_research import quartr_watchlist_bonus

        score += quartr_watchlist_bonus(record)
    except Exception:
        pass
    return _clamp(score)


def compute_avoid_score(record: Dict[str, Any]) -> float:
    score = 0.0
    if is_backtest_avoid(record):
        score += 40.0
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label == "WEAK":
        score += 25.0
    if record.get("data_status") == "BAD_DATA":
        score += 30.0
    if record.get("risk_status") == "BAD_RISK":
        score += 20.0
    if record.get("setup_label") == "No Trade":
        score += 15.0
    fb = record.get("historical_false_breakout_rate")
    if fb is not None:
        score += min(float(fb), 60.0) * 0.25
    rr = _rr_value(record)
    if rr is not None and rr < MIN_RR:
        score += 10.0
    return _clamp(score)


def compute_options_opportunity_score(record: Dict[str, Any]) -> float:
    score = 0.0
    grade = record.get("setup_label")
    if grade == "A":
        score += 18.0
    elif grade == "B":
        score += 14.0
    elif grade == "C":
        score += 8.0

    if record.get("data_status") == "OK":
        score += 12.0
    elif record.get("data_status") == "WARNING":
        score += 5.0
    else:
        score -= 15.0

    risk = record.get("risk_status")
    if risk == "OK":
        score += 12.0
    elif risk == "WARNING":
        score += 6.0
    elif risk == "BAD_RISK":
        score -= 25.0

    label = record.get("historical_dependability_label") or record.get("dependability_label")
    dep_points = {
        "DEPENDABLE": 12.0,
        "DEVELOPING": 9.0,
        "PROMISING": 6.0,
        "WEAK": -5.0,
        "AVOID": -25.0,
    }
    score += dep_points.get(str(label), 0.0)
    if is_backtest_avoid(record):
        score -= 20.0

    fb = record.get("historical_false_breakout_rate")
    if fb is not None:
        score -= min(float(fb), 60.0) * 0.15

    rp = record.get("risk_plan") or {}
    rr_quality = rp.get("rr_quality") or record.get("rr_quality")
    if rr_quality == "GOOD":
        score += 10.0
    elif rr_quality == "OK":
        score += 5.0
    elif rr_quality == "BAD":
        score -= 12.0

    atr_pct = _atr_pct(record)
    if atr_pct is not None:
        if 1.5 <= atr_pct <= 8.0:
            score += min(atr_pct * 2.0, 16.0)
        elif atr_pct > 8.0:
            score += 10.0
        else:
            score += 2.0

    vol = _volume_regime(record)
    if vol == "high":
        score += 10.0
    elif vol == "low":
        score -= 5.0

    bias = record.get("trade_bias")
    if bias in ("long", "short"):
        score += 10.0
    meta = record.get("rules_metadata") or {}
    if meta.get("phase_aligned"):
        score += 6.0
    if meta.get("reversal_setup"):
        score += 4.0

    dist_support, dist_resistance = _support_resistance_distance(record)
    if dist_support is not None and dist_support <= 3.0:
        score += 6.0
    if dist_resistance is not None and dist_resistance <= 3.0:
        score += 4.0

    if not record.get("trade_allowed"):
        score -= 8.0

    score += discount_options_bonus(record)
    return _clamp(score)


def suggested_direction(record: Dict[str, Any]) -> str:
    bias = str(record.get("trade_bias", "neutral")).lower()
    if bias == "long":
        return "bullish"
    if bias == "short":
        return "bearish"
    trend = str(record.get("primary_trend", "neutral")).lower()
    if trend == "bullish":
        return "bullish"
    if trend == "bearish":
        return "bearish"
    return "neutral"


def build_weekly_options_entry_note(record: Dict[str, Any]) -> str:
    """
    Research-only weekly options framing for momentum / ride-the-wave setups.
    Uses live scan price fields — not a trade command.
    """
    if expected_holding_window(record) != "weekly":
        return ""

    ticker = str(record.get("ticker") or "?").upper()
    price = record.get("current_price") or record.get("latest_close")
    try:
        price_f = float(price)
        price_txt = f"${price_f:.2f}"
    except (TypeError, ValueError):
        price_txt = "price n/a"

    direction = suggested_direction(record)
    style = likely_option_style(record, str(record.get("options_label") or "Needs Chain Check"))
    invalidation = record.get("invalidation_price") or record.get("stop_loss")
    try:
        inv_txt = f"${float(invalidation):.2f}" if invalidation is not None else "your invalidation"
    except (TypeError, ValueError):
        inv_txt = "your invalidation"

    if direction == "bullish" and style in ("call", "spread"):
        return (
            f"Weekly options research ({ticker} @ {price_txt}): momentum window — "
            f"ride-the-wave entry only if price holds above {inv_txt} with volume confirmation; "
            f"target ~5–10 DTE call or debit spread after manual chain liquidity check."
        )
    if direction == "bearish" and style in ("put", "spread"):
        return (
            f"Weekly options research ({ticker} @ {price_txt}): breakdown window — "
            f"ride-the-wave entry only if price stays below resistance with volume; "
            f"target ~5–10 DTE put or spread after manual chain review."
        )
    return (
        f"Weekly options research ({ticker} @ {price_txt}): wait for directional confirmation "
        f"before expressing — manual chain check required."
    )


def expected_holding_window(record: Dict[str, Any]) -> str:
    meta = record.get("rules_metadata") or {}
    atr_pct = _atr_pct(record) or 0.0
    if meta.get("reversal_setup"):
        return "swing"
    if record.get("setup_label") in ("A", "B") and atr_pct >= 3.0:
        return "weekly"
    if atr_pct >= 5.0:
        return "intraday"
    if record.get("setup_label") == "C":
        return "longer"
    return "swing"


def likely_option_style(record: Dict[str, Any], options_label: str) -> str:
    if options_label in ("Avoid Options", "Too Risky"):
        return "avoid"
    direction = suggested_direction(record)
    if options_label == "Stock/ETF Better":
        return "watch"
    if direction == "neutral":
        return "watch"
    atr_pct = _atr_pct(record) or 0.0
    if atr_pct >= 6.0 and record.get("risk_status") == "WARNING":
        return "spread"
    if direction == "bullish":
        return "call"
    if direction == "bearish":
        return "put"
    return "watch"


def _options_warnings(record: Dict[str, Any], options_label: str) -> List[str]:
    warnings: List[str] = []
    if record.get("risk_status") == "BAD_RISK":
        warnings.append("Risk gate failed — fix invalidation/R/R before options")
    if is_backtest_avoid(record):
        warnings.append("Backtest AVOID — historical edge weak for this pattern")
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 45:
        warnings.append(f"High false breakout rate ({fb}%)")
    if not record.get("trade_allowed"):
        warnings.append("Trade not allowed — research/watchlist only")
    atr_pct = _atr_pct(record)
    if atr_pct is not None and atr_pct < 1.0:
        warnings.append("Low ATR — options premium may not justify move")
    if _volume_regime(record) == "low":
        warnings.append("Low volume — check option liquidity manually")
    if options_label == "Needs Chain Check":
        warnings.append("Manual option chain review required — no auto contract selection")
    return warnings


def classify_options_label(record: Dict[str, Any], options_score: float, avoid_score: float) -> str:
    if avoid_score >= 55 or is_backtest_avoid(record):
        return "Avoid Options"
    if record.get("risk_status") == "BAD_RISK":
        return "Too Risky"
    if options_score >= 72 and is_trade_ready(record):
        return "Options Suitable"
    atr_pct = _atr_pct(record) or 0.0
    if options_score < 35:
        return "Too Risky"
    if atr_pct < 1.2 and _volume_regime(record) != "high":
        return "Stock/ETF Better"
    if options_score >= 50:
        return "Needs Chain Check"
    return "Too Risky"


def enrich_opportunity_scores(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach Phase B score fields to a scan record."""
    trade_ready_score = compute_trade_ready_score(record)
    watchlist_score = compute_watchlist_score(record)
    avoid_score = compute_avoid_score(record)
    options_opportunity_score = compute_options_opportunity_score(record)
    options_label = classify_options_label(record, options_opportunity_score, avoid_score)
    direction = suggested_direction(record)
    holding = expected_holding_window(record)
    style = likely_option_style(record, options_label)
    warnings = _options_warnings(record, options_label)
    manual_chain = options_label in ("Options Suitable", "Needs Chain Check")
    weekly_entry_note = build_weekly_options_entry_note(
        {
            **record,
            "options_label": options_label,
            "likely_option_style": style,
            "suggested_direction": direction,
            "expected_holding_window": holding,
        }
    )

    return {
        "trade_ready_score": trade_ready_score,
        "watchlist_score": watchlist_score,
        "avoid_score": avoid_score,
        "options_opportunity_score": options_opportunity_score,
        "options_label": options_label,
        "options_warnings": warnings,
        "manual_chain_check_required": manual_chain,
        "likely_option_style": style,
        "suggested_direction": direction,
        "expected_holding_window": holding,
        "weekly_options_entry_note": weekly_entry_note,
    }


def format_options_console_line(record: Dict[str, Any]) -> str:
    ticker = record.get("ticker") or "?"
    label = record.get("options_label", "Needs Chain Check")
    score = record.get("options_opportunity_score", 0)
    style = record.get("likely_option_style", "watch")
    warnings = record.get("options_warnings") or []
    warning = warnings[0] if warnings else ""
    parts = [str(ticker), str(label), f"Score {score}", f"Style {style}"]
    if warning:
        parts.append(f"Warning: {warning}")
    return "   · " + " | ".join(parts)
