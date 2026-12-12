"""
FULL TERMINAL — pattern validity windows and status.

Research-only. Every pattern must explain detection, confirmation, invalidation, validity.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

# Validity candle multipliers by timeframe (approximate bars until stale)
TF_VALIDITY_BARS = {
    "5m": 48,
    "15m": 32,
    "30m": 24,
    "45m": 20,
    "1h": 16,
    "1D": 15,
    "1W": 8,
}

STATUS_FORMING = "forming"
STATUS_ACTIVE = "active"
STATUS_CONFIRMED = "confirmed"
STATUS_FAILED = "failed"
STATUS_EXPIRED = "expired"
STATUS_INVALIDATED = "invalidated"


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def estimate_validity_window(timeframe: str, candle_count: int = 20, atr_pct: float = 2.0) -> Dict[str, Any]:
    bars = TF_VALIDITY_BARS.get(timeframe, 12)
    extension = min(bars, max(5, int(candle_count * 0.75)))
    return {
        "estimated_bars_remaining": extension,
        "validity_basis": f"{timeframe} pattern maturity + ATR context",
        "atr_pct_context": round(atr_pct, 2),
    }


def assess_pattern_validity(
    pattern: Dict[str, Any],
    *,
    current_price: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Return enriched pattern with status, validity window, and plain-English explanation."""
    now = now or datetime.now(timezone.utc)
    tf = str(pattern.get("timeframe") or "1D")
    detected_at = _parse_ts(pattern.get("detected_at") or pattern.get("detection_date"))
    inv = pattern.get("invalidation_candidate") or (pattern.get("key_levels") or {}).get("invalidation")
    tgt = pattern.get("target_candidate") or (pattern.get("key_levels") or {}).get("target")
    conf_level = (pattern.get("key_levels") or {}).get("breakout_watch") or (pattern.get("key_levels") or {}).get("confirmation")

    status = str(pattern.get("status") or STATUS_ACTIVE)
    reasons: List[str] = []
    confirms: List[str] = []
    invalidates: List[str] = []

    if detected_at:
        age_days = (now - detected_at.astimezone(timezone.utc)).days
        max_days = TF_VALIDITY_BARS.get(tf, 12)
        if age_days > max_days * 2:
            status = STATUS_EXPIRED
            reasons.append(f"pattern age {age_days}d exceeds typical {tf} validity window")

    price = current_price
    if price and inv:
        try:
            inv_f = float(inv)
            direction = str(pattern.get("direction") or "").lower()
            if direction == "bullish" and price < inv_f:
                status = STATUS_INVALIDATED
                invalidates.append(f"price {price:.2f} below invalidation {inv_f:.2f}")
            elif direction == "bearish" and price > inv_f:
                status = STATUS_INVALIDATED
                invalidates.append(f"price {price:.2f} above invalidation {inv_f:.2f}")
        except (TypeError, ValueError):
            pass

    if price and conf_level:
        try:
            conf_f = float(conf_level)
            direction = str(pattern.get("direction") or "").lower()
            if direction == "bullish" and price >= conf_f:
                status = STATUS_CONFIRMED
                confirms.append(f"price at/above confirmation {conf_f:.2f}")
            elif direction == "bearish" and price <= conf_f:
                status = STATUS_CONFIRMED
                confirms.append(f"price at/below confirmation {conf_f:.2f}")
        except (TypeError, ValueError):
            pass

    if price and tgt:
        try:
            tgt_f = float(tgt)
            direction = str(pattern.get("direction") or "").lower()
            if direction == "bullish" and price >= tgt_f:
                status = STATUS_CONFIRMED
                confirms.append("measured move target reached")
            elif direction == "bearish" and price <= tgt_f:
                status = STATUS_CONFIRMED
                confirms.append("measured move target reached")
        except (TypeError, ValueError):
            pass

    if status == STATUS_ACTIVE and not confirms:
        status = STATUS_FORMING if float(pattern.get("confidence") or 0) < 0.6 else STATUS_ACTIVE

    validity = estimate_validity_window(tf, candle_count=pattern.get("candle_count") or 20)

    explanation = pattern.get("evidence") or pattern.get("explanation") or ""
    if not explanation:
        explanation = (
            f"{pattern.get('pattern_name')} on {tf} — "
            f"{'confirmed' if status == STATUS_CONFIRMED else 'requires confirmation'}"
        )

    return {
        **pattern,
        "status": status,
        "pattern_start": pattern.get("pattern_start") or (detected_at.isoformat() if detected_at else None),
        "pattern_maturity": pattern.get("pattern_maturity") or validity.get("estimated_bars_remaining"),
        "estimated_validity_window": validity,
        "confirmation_level": conf_level,
        "invalidation_level": inv,
        "measured_move_target": tgt,
        "what_confirms": confirms or ["volume expansion through confirmation level", "hold above invalidation"],
        "what_invalidates": invalidates or ([f"break of invalidation {inv}"] if inv else ["structure break against pattern direction"]),
        "plain_english": explanation,
        "historical_win_rate": pattern.get("historical_win_rate"),
        "false_breakout_risk": pattern.get("false_breakout_risk") or "unknown — backtest sample may be insufficient",
        "source_data": pattern.get("source_data") or "local OHLCV + chart_patterns engine",
        "research_only": True,
    }


def enrich_patterns_with_validity(
    patterns: List[Dict[str, Any]],
    *,
    current_price: Optional[float] = None,
) -> List[Dict[str, Any]]:
    return [assess_pattern_validity(p, current_price=current_price) for p in patterns]
