"""
Phase E — Discount zone / low-point detector (research-only).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

DISCOUNT_LABELS = (
    "Deep Discount",
    "Near Support",
    "Accumulation Watch",
    "Pullback to Trend",
    "Extended / Chasing",
    "No Discount",
)


def _clamp(score: float) -> float:
    return round(max(0.0, min(score, 100.0)), 2)


def _price(record: Dict[str, Any]) -> Optional[float]:
    raw = record.get("current_price") or record.get("latest_close")
    if raw is None:
        return None
    try:
        val = float(raw)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _distance_above_low_pct(price: float, low: Optional[float]) -> Optional[float]:
    if low is None or low <= 0:
        return None
    return (price - low) / low * 100.0


def _nearest_support(record: Dict[str, Any], price: float) -> Optional[float]:
    levels = record.get("key_levels") or {}
    supports = [float(s) for s in (levels.get("support") or []) if s]
    tf = record.get("technical_features") or {}
    for key in ("low_20d", "low_50d", "low_200d"):
        val = tf.get(key)
        if val:
            try:
                supports.append(float(val))
            except (TypeError, ValueError):
                pass
    below = [s for s in supports if s <= price * 1.02]
    if below:
        return max(below)
    return max(supports) if supports else None


def _distance_to_support_pct(price: float, support: Optional[float]) -> Optional[float]:
    if support is None or support <= 0:
        return None
    return abs(price - support) / price * 100.0


def _distance_to_resistance_pct(record: Dict[str, Any], price: float) -> Optional[float]:
    levels = record.get("key_levels") or {}
    resistances = [float(r) for r in (levels.get("resistance") or []) if r]
    if not resistances:
        return None
    above = [r for r in resistances if r >= price * 0.98]
    if not above:
        return None
    nearest = min(above)
    return abs(nearest - price) / price * 100.0


def compute_discount_metrics(record: Dict[str, Any]) -> Dict[str, Any]:
    """Derive low-point distances and support context from scan record."""
    price = _price(record)
    tf = record.get("technical_features") or {}

    low_20 = tf.get("low_20d")
    low_50 = tf.get("low_50d")
    low_200 = tf.get("low_200d")

    dist_20 = _distance_above_low_pct(price, float(low_20)) if price and low_20 else None
    dist_50 = _distance_above_low_pct(price, float(low_50)) if price and low_50 else None
    dist_200 = _distance_above_low_pct(price, float(low_200)) if price and low_200 else None

    nearest_support = _nearest_support(record, price) if price else None
    dist_support = _distance_to_support_pct(price, nearest_support) if price else None
    dist_resistance = _distance_to_resistance_pct(record, price) if price else None

    volume_regime = str(tf.get("volume_regime") or "normal")
    obv_trend = str(tf.get("obv_trend") or "flat")
    trend = str(record.get("primary_trend") or "neutral").lower()

    accumulation_watch = bool(
        price
        and dist_20 is not None
        and dist_20 <= 8.0
        and volume_regime in ("high", "normal")
        and obv_trend == "rising"
        and trend in ("bullish", "sideways")
    )

    reclaim_signal = bool(
        price
        and nearest_support
        and price >= nearest_support * 1.002
        and dist_20 is not None
        and dist_20 <= 6.0
        and record.get("rules_metadata", {}).get("price_action_confirmed")
    )

    return {
        "distance_from_20d_low": round(dist_20, 2) if dist_20 is not None else None,
        "distance_from_50d_low": round(dist_50, 2) if dist_50 is not None else None,
        "distance_from_200d_low": round(dist_200, 2) if dist_200 is not None else None,
        "nearest_support": round(nearest_support, 2) if nearest_support else None,
        "distance_to_support_pct": round(dist_support, 2) if dist_support is not None else None,
        "distance_to_resistance_pct": round(dist_resistance, 2) if dist_resistance is not None else None,
        "reclaim_signal": reclaim_signal,
        "accumulation_watch": accumulation_watch,
    }


def classify_discount_label(record: Dict[str, Any], metrics: Dict[str, Any]) -> str:
    dist_20 = metrics.get("distance_from_20d_low")
    dist_50 = metrics.get("distance_from_50d_low")
    dist_200 = metrics.get("distance_from_200d_low")
    dist_support = metrics.get("distance_to_support_pct")
    dist_resistance = metrics.get("distance_to_resistance_pct")
    trend = str(record.get("primary_trend") or "neutral").lower()
    tf = record.get("technical_features") or {}

    if dist_20 is not None and dist_20 >= 12.0:
        return "Extended / Chasing"
    if dist_resistance is not None and dist_resistance <= 2.5 and dist_20 is not None and dist_20 >= 8.0:
        return "Extended / Chasing"

    if dist_200 is not None and dist_200 <= 5.0:
        return "Deep Discount"
    if dist_50 is not None and dist_50 <= 4.0:
        return "Deep Discount"

    if metrics.get("accumulation_watch"):
        return "Accumulation Watch"

    if dist_support is not None and dist_support <= 3.0:
        return "Near Support"

    ema_20 = tf.get("ema_20")
    ema_50 = tf.get("ema_50")
    price = _price(record)
    if trend == "bullish" and price:
        for ema in (ema_20, ema_50):
            if ema:
                try:
                    ema_f = float(ema)
                    if ema_f > 0 and 0 <= (price - ema_f) / ema_f * 100 <= 4.0:
                        return "Pullback to Trend"
                except (TypeError, ValueError):
                    pass

    return "No Discount"


def compute_discount_zone_score(record: Dict[str, Any], metrics: Dict[str, Any], label: str) -> float:
    base = {
        "Deep Discount": 88.0,
        "Near Support": 78.0,
        "Accumulation Watch": 82.0,
        "Pullback to Trend": 68.0,
        "Extended / Chasing": 18.0,
        "No Discount": 42.0,
    }.get(label, 42.0)

    dist_20 = metrics.get("distance_from_20d_low")
    if dist_20 is not None and label not in ("Extended / Chasing",):
        if dist_20 <= 3.0:
            base += 8.0
        elif dist_20 <= 6.0:
            base += 4.0
        elif dist_20 >= 10.0:
            base -= 8.0

    if metrics.get("reclaim_signal"):
        base += 6.0
    if metrics.get("accumulation_watch") and label != "Accumulation Watch":
        base += 4.0

    bias = str(record.get("trade_bias") or "").lower()
    if label in ("Deep Discount", "Near Support", "Accumulation Watch") and bias == "long":
        base += 5.0

    return _clamp(base)


def discount_watchlist_bonus(record: Dict[str, Any]) -> float:
    label = record.get("discount_label") or "No Discount"
    score = float(record.get("discount_zone_score") or 0)
    if label == "Extended / Chasing":
        return -14.0
    if label in ("Deep Discount", "Accumulation Watch"):
        return 12.0
    if label == "Near Support":
        return 10.0
    if label == "Pullback to Trend":
        return 6.0
    if score >= 70:
        return 5.0
    return 0.0


def discount_options_bonus(record: Dict[str, Any]) -> float:
    label = record.get("discount_label") or "No Discount"
    if label == "Extended / Chasing":
        return -8.0
    if label in ("Deep Discount", "Accumulation Watch", "Near Support"):
        return 6.0
    if label == "Pullback to Trend":
        return 3.0
    return 0.0


def format_discount_console_line(record: Dict[str, Any]) -> str:
    label = record.get("discount_label", "No Discount")
    score = record.get("discount_zone_score", 0)
    dist_20 = record.get("distance_from_20d_low")
    support = record.get("nearest_support")
    parts = [f"Discount: {label} ({score})"]
    if dist_20 is not None:
        parts.append(f"{dist_20}% above 20d low")
    if support:
        parts.append(f"support ${support}")
    if record.get("reclaim_signal"):
        parts.append("reclaim")
    if record.get("accumulation_watch"):
        parts.append("accumulation watch")
    return " | ".join(parts)


def enrich_discount_zone(record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach Phase E discount zone fields to a scan record."""
    metrics = compute_discount_metrics(record)
    label = classify_discount_label(record, metrics)
    score = compute_discount_zone_score(record, metrics, label)
    return {
        **metrics,
        "discount_label": label,
        "discount_zone_score": score,
    }
