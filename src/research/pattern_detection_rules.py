"""Phase 10 — deterministic pattern detection rules (candidates only)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.signal import find_peaks


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _pattern_id(name: str, tf: str, start: int, end: int) -> str:
    return f"{name}_{tf}_{start}_{end}"


def _base(
    *,
    pattern_name: str,
    timeframe: str,
    ticker: str,
    start_index: int,
    end_index: int,
    start_time: str,
    end_time: str,
    price_levels: Dict[str, Any],
    confirmation_level: Optional[float],
    invalidation_level: Optional[float],
    confidence: float,
    strictness: float,
    evidence_points: List[str],
    bars_used: int,
    status: str,
    reason: str,
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "pattern_id": _pattern_id(pattern_name, timeframe, start_index, end_index),
        "pattern_name": pattern_name,
        "timeframe": timeframe,
        "ticker": ticker.upper(),
        "start_index": start_index,
        "end_index": end_index,
        "start_time": start_time,
        "end_time": end_time,
        "price_levels": price_levels,
        "confirmation_level": confirmation_level,
        "invalidation_level": invalidation_level,
        "confidence": round(confidence, 3),
        "strictness_score": round(strictness, 3),
        "evidence_points": evidence_points,
        "bars_used": bars_used,
        "status": status,
        "reason": reason,
        "warnings": warnings or ["Pattern candidate — manual review required"],
        "research_only": True,
        "manual_review_required": status in ("candidate", "insufficient_data"),
        "detected_at": _now(),
    }


def _pivots(high: np.ndarray, low: np.ndarray, distance: int = 3) -> Tuple[np.ndarray, np.ndarray]:
    prom_h = np.std(high) * 0.25 if len(high) > 5 else 0.01
    prom_l = np.std(low) * 0.25 if len(low) > 5 else 0.01
    peaks, _ = find_peaks(high, distance=distance, prominence=max(prom_h, 0.01))
    troughs, _ = find_peaks(-low, distance=distance, prominence=max(prom_l, 0.01))
    return peaks, troughs


def detect_higher_high_higher_low(
    df: pd.DataFrame, ticker: str, timeframe: str
) -> Optional[Dict[str, Any]]:
    if len(df) < 30:
        return None
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    peaks, troughs = _pivots(high, low)
    if len(peaks) < 2 or len(troughs) < 2:
        return None
    ph = high[peaks[-2:]]
    pl = low[troughs[-2:]]
    if ph[1] > ph[0] and pl[1] > pl[0]:
        start_i = int(troughs[-2])
        end_i = len(df) - 1
        return _base(
            pattern_name="higher_high_higher_low",
            timeframe=timeframe,
            ticker=ticker,
            start_index=start_i,
            end_index=end_i,
            start_time=str(df.index[start_i])[:19],
            end_time=str(df.index[end_i])[:19],
            price_levels={"swing_high": float(ph[-1]), "swing_low": float(pl[-1])},
            confirmation_level=float(ph[-1]),
            invalidation_level=float(pl[-1]),
            confidence=0.62,
            strictness=0.55,
            evidence_points=["Two higher swing highs", "Two higher swing lows"],
            bars_used=end_i - start_i + 1,
            status="candidate",
            reason="Sequential HH/HL structure observed in recent pivots",
        )
    return None


def detect_lower_high_lower_low(
    df: pd.DataFrame, ticker: str, timeframe: str
) -> Optional[Dict[str, Any]]:
    if len(df) < 30:
        return None
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    peaks, troughs = _pivots(high, low)
    if len(peaks) < 2 or len(troughs) < 2:
        return None
    ph = high[peaks[-2:]]
    pl = low[troughs[-2:]]
    if ph[1] < ph[0] and pl[1] < pl[0]:
        start_i = int(peaks[-2])
        end_i = len(df) - 1
        return _base(
            pattern_name="lower_high_lower_low",
            timeframe=timeframe,
            ticker=ticker,
            start_index=start_i,
            end_index=end_i,
            start_time=str(df.index[start_i])[:19],
            end_time=str(df.index[end_i])[:19],
            price_levels={"swing_high": float(ph[-1]), "swing_low": float(pl[-1])},
            confirmation_level=float(pl[-1]),
            invalidation_level=float(ph[-1]),
            confidence=0.62,
            strictness=0.55,
            evidence_points=["Two lower swing highs", "Two lower swing lows"],
            bars_used=end_i - start_i + 1,
            status="candidate",
            reason="Sequential LH/LL structure observed in recent pivots",
        )
    return None


def detect_consolidation_range(
    df: pd.DataFrame, ticker: str, timeframe: str, window: int = 30
) -> Optional[Dict[str, Any]]:
    if len(df) < window:
        return None
    seg = df.tail(window)
    h = seg["High"].values.astype(float)
    l = seg["Low"].values.astype(float)
    c = seg["Close"].values.astype(float)
    rng = float(h.max() - l.min())
    if rng <= 0:
        return None
    mid = (h.max() + l.min()) / 2
    if mid <= 0:
        return None
    if rng / mid > 0.08:
        return None
    start_i = len(df) - window
    end_i = len(df) - 1
    return _base(
        pattern_name="consolidation_range",
        timeframe=timeframe,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"range_high": float(h.max()), "range_low": float(l.min()), "mid": round(mid, 2)},
        confirmation_level=float(h.max()),
        invalidation_level=float(l.min()),
        confidence=0.58,
        strictness=0.5,
        evidence_points=[f"Range width {round(rng/mid*100,2)}% over {window} bars"],
        bars_used=window,
        status="candidate",
        reason="Price contained in narrow range — consolidation candidate",
    )


def detect_breakout_resistance(
    df: pd.DataFrame, ticker: str, timeframe: str, window: int = 40
) -> Optional[Dict[str, Any]]:
    if len(df) < window + 5:
        return None
    high = df["High"].values.astype(float)
    close = df["Close"].values.astype(float)
    resistance = float(np.max(high[-window:-1]))
    if close[-1] <= resistance:
        return None
    start_i = len(df) - window
    end_i = len(df) - 1
    return _base(
        pattern_name="breakout_above_resistance",
        timeframe=timeframe,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"resistance": resistance, "close": float(close[-1])},
        confirmation_level=resistance,
        invalidation_level=float(np.min(df["Low"].values[-window:])),
        confidence=0.6,
        strictness=0.52,
        evidence_points=["Close above prior resistance zone"],
        bars_used=window,
        status="candidate",
        reason="Close cleared recent resistance — breakout candidate",
    )


def detect_breakdown_support(
    df: pd.DataFrame, ticker: str, timeframe: str, window: int = 40
) -> Optional[Dict[str, Any]]:
    if len(df) < window + 5:
        return None
    low = df["Low"].values.astype(float)
    close = df["Close"].values.astype(float)
    support = float(np.min(low[-window:-1]))
    if close[-1] >= support:
        return None
    start_i = len(df) - window
    end_i = len(df) - 1
    return _base(
        pattern_name="breakdown_below_support",
        timeframe=timeframe,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"support": support, "close": float(close[-1])},
        confirmation_level=support,
        invalidation_level=float(np.max(df["High"].values[-window:])),
        confidence=0.6,
        strictness=0.52,
        evidence_points=["Close below prior support zone"],
        bars_used=window,
        status="candidate",
        reason="Close broke recent support — breakdown candidate",
    )


def _triangle_candidate(
    df: pd.DataFrame,
    ticker: str,
    timeframe: str,
    variant: str,
    window: int = 45,
) -> Optional[Dict[str, Any]]:
    if len(df) < window:
        return None
    h = df["High"].values[-window:].astype(float)
    l = df["Low"].values[-window:].astype(float)
    x = np.arange(len(h))
    hs, _ = np.polyfit(x, h, 1)
    ls, _ = np.polyfit(x, l, 1)
    width_start = h[0] - l[0]
    width_end = h[-1] - l[-1]
    if width_end >= width_start * 0.9:
        return None
    ok = False
    if variant == "ascending" and abs(hs) < 0.001 and ls > 0:
        ok = True
    elif variant == "descending" and hs < 0 and abs(ls) < 0.001:
        ok = True
    elif variant == "symmetrical" and hs < 0 and ls > 0:
        ok = True
    if not ok:
        return None
    start_i = len(df) - window
    end_i = len(df) - 1
    return _base(
        pattern_name=f"{variant}_triangle_candidate",
        timeframe=timeframe,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"apex_zone_high": float(h[-1]), "apex_zone_low": float(l[-1])},
        confirmation_level=float(h[-1]) if variant != "descending" else float(l[-1]),
        invalidation_level=float(l[-1]) if variant != "descending" else float(h[-1]),
        confidence=0.55,
        strictness=0.48,
        evidence_points=[f"Contracting range with {variant} slope geometry"],
        bars_used=window,
        status="candidate",
        reason=f"{variant.replace('_', ' ').title()} triangle geometry candidate",
    )


def _wedge_candidate(df, ticker, tf, rising: bool, window: int = 40) -> Optional[Dict[str, Any]]:
    if len(df) < window:
        return None
    h = df["High"].values[-window:].astype(float)
    l = df["Low"].values[-window:].astype(float)
    x = np.arange(len(h))
    hs, _ = np.polyfit(x, h, 1)
    ls, _ = np.polyfit(x, l, 1)
    width_start = h[0] - l[0]
    width_end = h[-1] - l[-1]
    if width_end >= width_start * 0.85:
        return None
    name = "rising_wedge_candidate" if rising else "falling_wedge_candidate"
    if rising:
        if hs <= 0 or ls <= 0 or hs <= ls:
            return None
    else:
        if hs >= 0 or ls >= 0 or abs(hs) <= abs(ls):
            return None
    start_i = len(df) - window
    end_i = len(df) - 1
    return _base(
        pattern_name=name,
        timeframe=tf,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"upper": float(h[-1]), "lower": float(l[-1])},
        confirmation_level=float(h[-1]),
        invalidation_level=float(l[-1]),
        confidence=0.57,
        strictness=0.5,
        evidence_points=["Converging trendlines with wedge geometry"],
        bars_used=window,
        status="candidate",
        reason=f"{'Rising' if rising else 'Falling'} wedge candidate",
    )


def detect_double_top_bottom(
    df: pd.DataFrame, ticker: str, timeframe: str
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if len(df) < 40:
        return out
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    close = df["Close"].values.astype(float)
    peaks, troughs = _pivots(high, low, distance=5)
    if len(peaks) >= 2:
        p1, p2 = peaks[-2], peaks[-1]
        if abs(high[p1] - high[p2]) / high[p2] < 0.02:
            neckline = float(np.min(low[p1:p2 + 1]))
            if close[-1] < neckline * 0.995:
                out.append(
                    _base(
                        pattern_name="double_top_candidate",
                        timeframe=timeframe,
                        ticker=ticker,
                        start_index=int(p1),
                        end_index=len(df) - 1,
                        start_time=str(df.index[p1])[:19],
                        end_time=str(df.index[-1])[:19],
                        price_levels={"peak1": float(high[p1]), "peak2": float(high[p2]), "neckline": neckline},
                        confirmation_level=neckline,
                        invalidation_level=float(max(high[p1], high[p2])),
                        confidence=0.56,
                        strictness=0.45,
                        evidence_points=["Two similar peaks", "Neckline break attempt"],
                        bars_used=len(df) - int(p1),
                        status="candidate",
                        reason="Double top geometry with neckline interaction",
                    )
                )
    if len(troughs) >= 2:
        t1, t2 = troughs[-2], troughs[-1]
        if abs(low[t1] - low[t2]) / low[t2] < 0.02:
            neckline = float(np.max(high[t1:t2 + 1]))
            if close[-1] > neckline * 1.005:
                out.append(
                    _base(
                        pattern_name="double_bottom_candidate",
                        timeframe=timeframe,
                        ticker=ticker,
                        start_index=int(t1),
                        end_index=len(df) - 1,
                        start_time=str(df.index[t1])[:19],
                        end_time=str(df.index[-1])[:19],
                        price_levels={"trough1": float(low[t1]), "trough2": float(low[t2]), "neckline": neckline},
                        confirmation_level=neckline,
                        invalidation_level=float(min(low[t1], low[t2])),
                        confidence=0.56,
                        strictness=0.45,
                        evidence_points=["Two similar troughs", "Neckline reclaim attempt"],
                        bars_used=len(df) - int(t1),
                        status="candidate",
                        reason="Double bottom geometry with neckline interaction",
                    )
                )
    return out


def detect_head_shoulders(
    df: pd.DataFrame, ticker: str, timeframe: str, inverse: bool = False
) -> Optional[Dict[str, Any]]:
    """Strict H&S — requires 3 pivots with middle extreme."""
    if len(df) < 60:
        return None
    high = df["High"].values.astype(float)
    low = df["Low"].values.astype(float)
    if inverse:
        peaks, troughs = _pivots(high, low, distance=6)
        if len(troughs) < 3:
            return None
        t = troughs[-3:]
        vals = low[t]
        if not (vals[1] < vals[0] and vals[1] < vals[2] and abs(vals[0] - vals[2]) / vals[1] < 0.03):
            return None
        neckline = float(np.max(high[t[0]: t[2] + 1]))
        name = "inverse_head_shoulders_candidate"
        conf = neckline
        inv = float(vals[1])
    else:
        peaks, troughs = _pivots(high, low, distance=6)
        if len(peaks) < 3:
            return None
        p = peaks[-3:]
        vals = high[p]
        if not (vals[1] > vals[0] and vals[1] > vals[2] and abs(vals[0] - vals[2]) / vals[1] < 0.03):
            return None
        neckline = float(np.min(low[p[0]: p[2] + 1]))
        name = "head_shoulders_candidate"
        conf = neckline
        inv = float(vals[1])
    start_i = int((troughs[-3] if inverse else peaks[-3]))
    end_i = len(df) - 1
    return _base(
        pattern_name=name,
        timeframe=timeframe,
        ticker=ticker,
        start_index=start_i,
        end_index=end_i,
        start_time=str(df.index[start_i])[:19],
        end_time=str(df.index[end_i])[:19],
        price_levels={"neckline": neckline, "head": float(vals[1])},
        confirmation_level=conf,
        invalidation_level=inv,
        confidence=0.5,
        strictness=0.65,
        evidence_points=["Three-pivot strict geometry met"],
        bars_used=end_i - start_i + 1,
        status="candidate",
        reason="Strict head-and-shoulders geometry — candidate only",
        warnings=["Complex pattern — manual review required", "Not confirmed without volume/retest evidence"],
    )


def run_all_pattern_rules(
    df: pd.DataFrame,
    ticker: str,
    timeframe: str,
) -> List[Dict[str, Any]]:
    """Run all deterministic pattern rules on loaded bars."""
    if df.empty or len(df) < 20:
        return [
            _base(
                pattern_name="none",
                timeframe=timeframe,
                ticker=ticker,
                start_index=0,
                end_index=0,
                start_time="",
                end_time="",
                price_levels={},
                confirmation_level=None,
                invalidation_level=None,
                confidence=0.0,
                strictness=0.0,
                evidence_points=[],
                bars_used=len(df),
                status="insufficient_data",
                reason=f"Insufficient bars ({len(df)}) for pattern scan",
            )
        ]

    patterns: List[Dict[str, Any]] = []
    singles = [
        detect_higher_high_higher_low,
        detect_lower_high_lower_low,
        detect_consolidation_range,
        detect_breakout_resistance,
        detect_breakdown_support,
        lambda d, t, tf: _triangle_candidate(d, t, tf, "ascending"),
        lambda d, t, tf: _triangle_candidate(d, t, tf, "descending"),
        lambda d, t, tf: _triangle_candidate(d, t, tf, "symmetrical"),
        lambda d, t, tf: _wedge_candidate(d, t, tf, rising=True),
        lambda d, t, tf: _wedge_candidate(d, t, tf, rising=False),
        lambda d, t, tf: detect_head_shoulders(d, t, tf, inverse=False),
        lambda d, t, tf: detect_head_shoulders(d, t, tf, inverse=True),
    ]
    for fn in singles:
        try:
            p = fn(df, ticker, timeframe)
            if p:
                patterns.append(p)
        except Exception:
            continue
    patterns.extend(detect_double_top_bottom(df, ticker, timeframe))

    # Legacy chart_patterns detectors for overlap
    try:
        from src.research.chart_patterns import detect_chart_patterns

        legacy = detect_chart_patterns(df, ticker, timeframe)
        for lp in legacy:
            patterns.append(
                _base(
                    pattern_name=str(lp.get("pattern_name") or "legacy_pattern"),
                    timeframe=timeframe,
                    ticker=ticker,
                    start_index=max(0, len(df) - 40),
                    end_index=len(df) - 1,
                    start_time=str(df.index[max(0, len(df) - 40)])[:19],
                    end_time=str(df.index[-1])[:19],
                    price_levels=lp.get("key_levels") or {},
                    confirmation_level=(lp.get("key_levels") or {}).get("breakout_watch"),
                    invalidation_level=lp.get("invalidation_candidate"),
                    confidence=float(lp.get("confidence") or 0.5),
                    strictness=0.45,
                    evidence_points=[str(lp.get("evidence") or "legacy detector")],
                    bars_used=min(40, len(df)),
                    status="candidate",
                    reason="Legacy chart pattern detector candidate",
                )
            )
    except Exception:
        pass

    return patterns
