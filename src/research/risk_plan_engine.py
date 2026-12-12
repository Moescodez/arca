"""
RISKPLAN1-DEEP — Multi-method target, invalidation, and R/R engine.

Research-only. Never uses analyst price targets as system targets.
Does not invent levels when structure is absent.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional, Tuple

import pandas as pd

from configs.settings import MIN_RR
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch
from src.processors.price_sanity import INVALIDATION_RISK_BAD_PCT, INVALIDATION_RISK_WARN_PCT
from src.processors.trade_levels import (
    ATR_STOP_MULT,
    ATR_TARGET_MULT,
    _nearest_above,
    _nearest_below,
    _pattern_measured_move,
    _recent_swing_high,
    _recent_swing_low,
    _resistance_candidates,
    _support_candidates,
)

RiskPlanType = Literal["promotable", "watchlist_only", "diagnostic_only", "unavailable"]
RiskLabel = Literal["GOOD_RISK", "ACCEPTABLE_RISK", "WEAK_RISK", "BAD_RISK", "NO_VALID_PLAN"]

# Standard blocker codes consumed by Top 5 / dashboard / diagnostics
BLOCK_MISSING_TARGET = "missing_target"
BLOCK_MISSING_INVALIDATION = "missing_invalidation"
BLOCK_RR_BELOW = "rr_below_threshold"
BLOCK_INV_TOO_WIDE = "invalidation_too_wide"
BLOCK_WEAK_STRUCTURE = "weak_structure"
BLOCK_INSUFFICIENT_OHLCV = "insufficient_ohlcv"
BLOCK_CONFLICTING_TREND = "conflicting_trend"

NO_STRUCTURAL_PLAN = "No valid structural plan"

MIN_TARGET_DISTANCE_PCT = 0.5
MAX_TARGET_DISTANCE_PCT = 80.0
GOOD_RR = 2.0


@dataclass
class LevelCandidate:
    method: str
    price: float
    distance_pct: float
    source: str
    confidence: float
    selected_reason: str = ""
    usable_for_rr: bool = True
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DeepRiskPlanResult:
    entry_reference_price: Optional[float] = None
    target_price: Optional[float] = None
    invalidation_price: Optional[float] = None
    target_source: str = "missing"
    invalidation_source: str = "missing"
    estimated_rr: Optional[float] = None
    upside_pct: Optional[float] = None
    downside_pct: Optional[float] = None
    invalidation_distance_pct: Optional[float] = None
    risk_label: RiskLabel = "NO_VALID_PLAN"
    risk_plan_type: RiskPlanType = "unavailable"
    effective_bias: str = "neutral"
    trade_bias: str = "watch"
    target_candidates: List[LevelCandidate] = field(default_factory=list)
    invalidation_candidates: List[LevelCandidate] = field(default_factory=list)
    analyst_target: Optional[float] = None
    unavailable_reason: str = ""
    stop_logic: str = ""
    block_reasons: List[str] = field(default_factory=list)
    target_quality: str = "MISSING"
    invalidation_quality: str = "MISSING"
    structure_confidence: str = "low"
    volume_confirmation: str = "unknown"
    trend_alignment: str = "unknown"
    next_research_action: str = ""
    research_only: bool = True

    def to_risk_plan_dict(self) -> Dict[str, Any]:
        return {
            "research_only": True,
            "entry_reference_price": self.entry_reference_price,
            "current_price": self.entry_reference_price,
            "target_price": self.target_price,
            "invalidation_price": self.invalidation_price,
            "invalidation_level": self.invalidation_price,
            "target_source": self.target_source,
            "invalidation_source": self.invalidation_source,
            "target_method": self.target_source,
            "invalidation_method": self.invalidation_source,
            "target_quality": self.target_quality,
            "invalidation_quality": self.invalidation_quality,
            "structure_confidence": self.structure_confidence,
            "volume_confirmation": self.volume_confirmation,
            "trend_alignment": self.trend_alignment,
            "next_research_action": self.next_research_action,
            "estimated_rr": self.estimated_rr,
            "risk_reward_ratio": self.estimated_rr,
            "rr_ratio": self.estimated_rr,
            "upside_pct": self.upside_pct,
            "downside_pct": self.downside_pct,
            "invalidation_distance_pct": self.invalidation_distance_pct,
            "risk_label": self.risk_label,
            "risk_plan_type": self.risk_plan_type,
            "effective_bias": self.effective_bias,
            "trade_bias": self.trade_bias,
            "target_candidates": [c.to_dict() for c in self.target_candidates],
            "invalidation_candidates": [c.to_dict() for c in self.invalidation_candidates],
            "analyst_target": self.analyst_target,
            "unavailable_reason": self.unavailable_reason,
            "stop_logic": self.stop_logic,
            "block_reasons": list(self.block_reasons),
            "complete": self.target_price is not None and self.invalidation_price is not None,
            "trade_allowed": self.risk_plan_type == "promotable"
            and self.risk_label in ("GOOD_RISK", "ACCEPTABLE_RISK")
            and self.effective_bias not in ("neutral", "avoid"),
        }


def _pct_dist(price: float, level: float) -> float:
    if price <= 0:
        return 0.0
    return round(abs(level - price) / price * 100, 2)


def _quality_from_source(source: str, confidence: float = 0.5) -> str:
    if source in ("structure", "pattern_measured_move"):
        return "STRONG" if confidence >= 0.75 else "OK"
    if source == "ema":
        return "OK"
    if source == "atr_fallback":
        return "WEAK"
    return "MISSING"


def _structure_confidence_label(tgt_source: str, inv_source: str) -> str:
    if tgt_source in ("structure", "pattern_measured_move") and inv_source in ("structure", "pattern_measured_move", "ema"):
        return "high"
    if tgt_source == "atr_fallback" or inv_source == "atr_fallback":
        return "low"
    return "medium"


def _load_chart_context(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.chart_indicators import load_indicators_cache

        ind = load_indicators_cache(ticker.upper(), "1D")
        if not ind or ind.get("status") != "ok":
            return {}
        vol = ind.get("volume") or {}
        trend = ind.get("trend") or {}
        return {
            "trend_label": trend.get("label"),
            "relative_volume": vol.get("relative_volume"),
            "volume_spike": vol.get("volume_spike"),
            "ema_stack": (ind.get("moving_averages") or {}).get("ema_stack"),
        }
    except Exception:
        return {}


def _trend_conflicts(record: Dict[str, Any], indicators: IndicatorSnapshot, effective_bias: str) -> bool:
    trade_bias = str(record.get("trade_bias") or "watch").lower()
    if trade_bias not in ("long", "short"):
        return False
    trend = str(indicators.trend or "").lower()
    if trade_bias == "long" and trend in ("bearish", "strong_bearish"):
        return True
    if trade_bias == "short" and trend in ("bullish", "strong_bullish"):
        return True
    return False


def _append_block(result: DeepRiskPlanResult, code: str) -> None:
    if code not in result.block_reasons:
        result.block_reasons.append(code)


def _set_no_plan(result: DeepRiskPlanResult, detail: str) -> None:
    result.risk_label = "NO_VALID_PLAN"
    result.unavailable_reason = f"{NO_STRUCTURAL_PLAN} — {detail}"


def _extract_analyst_target(record: Dict[str, Any]) -> Optional[float]:
    fund = (record.get("analyst_reports") or {}).get("fundamentals") or {}
    for key in ("analyst_price_target", "price_target", "consensus_target"):
        val = fund.get(key) or record.get(key)
        try:
            if val is not None:
                f = float(val)
                if f > 0:
                    return f
        except (TypeError, ValueError):
            continue
    return None


def resolve_effective_bias(
    record: Dict[str, Any],
    indicators: IndicatorSnapshot,
) -> Tuple[str, RiskPlanType, str]:
    """Return (effective_bias, risk_plan_type_hint, reason)."""
    trade_bias = str(record.get("trade_bias") or "watch").lower()
    classification = str(
        record.get("research_classification")
        or (record.get("research_board_summary") or {}).get("research_classification")
        or ""
    ).lower()
    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    technical_bias = str(tech.get("technical_bias") or record.get("technical_bias") or "").lower()
    trend = str(indicators.trend or "").lower()
    bullish = technical_bias in ("long", "bullish") or trend in ("bullish", "strong_bullish")
    bearish = technical_bias in ("short", "bearish") or trend in ("bearish", "strong_bearish")

    if "avoid" in classification:
        if bullish and not bearish:
            return "long", "diagnostic_only", "classification avoid — diagnostic levels only (not promotable)"
        if bearish and not bullish:
            return "short", "diagnostic_only", "classification avoid — diagnostic levels only (not promotable)"
        return "neutral", "diagnostic_only", "classification avoid — no directional structure for diagnostic plan"

    if trade_bias in ("long", "short"):
        return trade_bias, "promotable", f"actionable bias {trade_bias}"

    if bullish and not bearish:
        return "long", "watchlist_only", "watch/neutral with bullish structure — provisional long plan"
    if bearish and not bullish:
        return "short", "watchlist_only", "watch/neutral with bearish structure — provisional short plan"

    return "neutral", "unavailable", "no directional bias — no risk plan"


def _backtest_allows_pattern(record: Dict[str, Any]) -> bool:
    label = str(
        (record.get("analyst_reports") or {}).get("backtest", {}).get("backtest_edge_label")
        or record.get("historical_dependability_label")
        or ""
    ).upper()
    return label not in ("INSUFFICIENT", "AVOID", "")


def build_target_candidates(
    indicators: IndicatorSnapshot,
    bias: str,
    df: Optional[pd.DataFrame],
    patterns: Optional[List[PatternMatch]],
    *,
    backtest_ok: bool,
    price: float,
) -> List[LevelCandidate]:
    candidates: List[LevelCandidate] = []
    atr = indicators.atr or 0.0

    if bias == "long":
        for src, lvl in _resistance_candidates(indicators, df, price):
            dist = _pct_dist(price, lvl)
            conf = 0.85 if src in ("resistance", "swing_high") else 0.75
            candidates.append(
                LevelCandidate(
                    method=src,
                    price=round(lvl, 2),
                    distance_pct=dist,
                    source="structure",
                    confidence=conf,
                    usable_for_rr=dist >= MIN_TARGET_DISTANCE_PCT,
                    warnings=["target too close"] if dist < MIN_TARGET_DISTANCE_PCT else [],
                )
            )
        swing = _recent_swing_high(df, price)
        if swing and not any(c.method == "swing_high" for c in candidates):
            dist = _pct_dist(price, swing)
            candidates.append(
                LevelCandidate(
                    method="swing_high",
                    price=round(swing, 2),
                    distance_pct=dist,
                    source="structure",
                    confidence=0.8,
                    usable_for_rr=dist >= MIN_TARGET_DISTANCE_PCT,
                )
            )
        if backtest_ok and patterns:
            measured = _pattern_measured_move(patterns, bias, price)
            if measured:
                pname, lvl = measured
                dist = _pct_dist(price, lvl)
                candidates.append(
                    LevelCandidate(
                        method=f"pattern:{pname}",
                        price=round(lvl, 2),
                        distance_pct=dist,
                        source="pattern_measured_move",
                        confidence=0.7,
                        usable_for_rr=dist >= MIN_TARGET_DISTANCE_PCT,
                    )
                )
        if atr > 0:
            for mult, label in ((1.0, "atr_1x"), (2.0, "atr_2x")):
                tgt = price + mult * atr
                dist = _pct_dist(price, tgt)
                candidates.append(
                    LevelCandidate(
                        method=label,
                        price=round(tgt, 2),
                        distance_pct=dist,
                        source="atr_fallback",
                        confidence=0.45 if mult == 1.0 else 0.35,
                        usable_for_rr=True,
                        warnings=["ATR fallback — not structural target"],
                    )
                )

    elif bias == "short":
        for src, lvl in _support_candidates(indicators, df, price):
            dist = _pct_dist(price, lvl)
            candidates.append(
                LevelCandidate(
                    method=src,
                    price=round(lvl, 2),
                    distance_pct=dist,
                    source="structure",
                    confidence=0.85 if src in ("support", "swing_low") else 0.75,
                    usable_for_rr=dist >= MIN_TARGET_DISTANCE_PCT,
                )
            )
        if backtest_ok and patterns:
            measured = _pattern_measured_move(patterns, bias, price)
            if measured:
                pname, lvl = measured
                candidates.append(
                    LevelCandidate(
                        method=f"pattern:{pname}",
                        price=round(lvl, 2),
                        distance_pct=_pct_dist(price, lvl),
                        source="pattern_measured_move",
                        confidence=0.7,
                        usable_for_rr=True,
                    )
                )
        if atr > 0:
            for mult, label in ((1.0, "atr_1x"), (2.0, "atr_2x")):
                tgt = price - mult * atr
                candidates.append(
                    LevelCandidate(
                        method=label,
                        price=round(tgt, 2),
                        distance_pct=_pct_dist(price, tgt),
                        source="atr_fallback",
                        confidence=0.45,
                        usable_for_rr=True,
                        warnings=["ATR fallback — not structural target"],
                    )
                )

    # Filter unrealistic distance
    filtered = []
    for c in candidates:
        if c.distance_pct > MAX_TARGET_DISTANCE_PCT:
            c.warnings.append("target distance unrealistic")
            c.usable_for_rr = False
        filtered.append(c)
    return filtered


def build_invalidation_candidates(
    indicators: IndicatorSnapshot,
    bias: str,
    df: Optional[pd.DataFrame],
    *,
    price: float,
) -> List[LevelCandidate]:
    candidates: List[LevelCandidate] = []
    atr = indicators.atr or 0.0

    def _add(method: str, lvl: float, source: str, confidence: float, warnings: Optional[List[str]] = None):
        if bias == "long" and lvl >= price:
            return
        if bias == "short" and lvl <= price:
            return
        dist = _pct_dist(price, lvl)
        candidates.append(
            LevelCandidate(
                method=method,
                price=round(lvl, 2),
                distance_pct=dist,
                source=source,
                confidence=confidence,
                usable_for_rr=True,
                warnings=list(warnings or []),
            )
        )

    if bias == "long":
        swing = _recent_swing_low(df, price)
        if swing:
            _add("swing_low", swing, "structure", 0.85)
        if 0 < indicators.support < price:
            _add("support", indicators.support, "structure", 0.8)
        if 0 < indicators.pivot_s1 < price:
            _add("pivot_s1", indicators.pivot_s1, "structure", 0.75)
        for ema, name in ((indicators.ema_20, "ema_20"), (indicators.ema_50, "ema_50"), (indicators.ema_200, "ema_200")):
            if ema > 0 and ema < price:
                conf = 0.7 if name == "ema_20" else 0.65 if name == "ema_50" else 0.55
                _add(name, ema, "ema", conf)
        if atr > 0:
            for mult, label in ((1.0, "atr_1x"), (1.5, "atr_1.5x")):
                lvl = price - mult * atr
                _add(label, lvl, "atr_fallback", 0.4, ["ATR invalidation fallback"])

    elif bias == "short":
        swing = _recent_swing_high(df, price)
        if swing:
            _add("swing_high", swing, "structure", 0.85)
        if indicators.resistance > price:
            _add("resistance", indicators.resistance, "structure", 0.8)
        for ema, name in ((indicators.ema_20, "ema_20"), (indicators.ema_50, "ema_50")):
            if ema > price:
                _add(name, ema, "ema", 0.65)
        if atr > 0:
            lvl = price + ATR_STOP_MULT * atr
            _add("atr_fallback", lvl, "atr_fallback", 0.4, ["ATR invalidation fallback"])

    for c in candidates:
        if c.distance_pct > INVALIDATION_RISK_BAD_PCT:
            c.warnings.append("invalidation distance too far")
            c.usable_for_rr = False
        elif c.distance_pct > INVALIDATION_RISK_WARN_PCT:
            c.warnings.append("invalidation distance wide")
    return candidates


def _select_best(candidates: List[LevelCandidate], *, prefer_structure: bool = True) -> Optional[LevelCandidate]:
    usable = [c for c in candidates if c.usable_for_rr]
    if not usable:
        return None

    def _rank(c: LevelCandidate) -> Tuple[int, float, float]:
        structural = 0 if c.source in ("structure", "pattern_measured_move") else 1
        if not prefer_structure:
            structural = 0
        return (structural, -c.confidence, c.distance_pct)

    best = min(usable, key=_rank)
    best.selected_reason = f"Selected {best.method} ({best.source}, confidence {best.confidence})"
    return best


def _pair_rr(price: float, bias: str, tgt: LevelCandidate, inv: LevelCandidate) -> float:
    if bias == "long":
        if tgt.price <= price or inv.price >= price:
            return 0.0
    elif bias == "short":
        if tgt.price >= price or inv.price <= price:
            return 0.0
    risk = abs(price - inv.price)
    reward = abs(tgt.price - price)
    if risk <= 0:
        return 0.0
    return reward / risk


def _select_best_pair(
    tgt_cands: List[LevelCandidate],
    inv_cands: List[LevelCandidate],
    *,
    price: float,
    bias: str,
) -> Tuple[Optional[LevelCandidate], Optional[LevelCandidate]]:
    """Pick target/invalidation pair from real candidates — maximize structural R/R."""
    usable_tgt = [c for c in tgt_cands if c.usable_for_rr]
    usable_inv = [c for c in inv_cands if c.usable_for_rr]
    if not usable_tgt or not usable_inv:
        return _select_best(tgt_cands), _select_best(inv_cands)

    def _structural_penalty(tgt: LevelCandidate, inv: LevelCandidate) -> int:
        if tgt.source == "atr_fallback" or inv.source == "atr_fallback":
            return 2
        tgt_ok = tgt.source in ("structure", "pattern_measured_move")
        inv_ok = inv.source in ("structure", "pattern_measured_move", "ema")
        return 0 if tgt_ok and inv_ok else 1

    best_pair: Optional[Tuple[LevelCandidate, LevelCandidate]] = None
    best_rank: Optional[Tuple[int, int, int, float]] = None

    for tgt in usable_tgt:
        for inv in usable_inv:
            rr = _pair_rr(price, bias, tgt, inv)
            if rr <= 0:
                continue
            rank = (
                _structural_penalty(tgt, inv),
                0 if rr >= MIN_RR else 1,
                1 if inv.distance_pct > INVALIDATION_RISK_BAD_PCT else 0,
                -rr,
            )
            if best_rank is None or rank < best_rank:
                best_rank = rank
                best_pair = (tgt, inv)

    if not best_pair:
        return _select_best(tgt_cands), _select_best(inv_cands)

    sel_tgt, sel_inv = best_pair
    rr_val = round(_pair_rr(price, bias, sel_tgt, sel_inv), 2)
    sel_tgt.selected_reason = (
        f"Selected {sel_tgt.method} paired with {sel_inv.method} invalidation "
        f"(R/R {rr_val}, {sel_tgt.source})"
    )
    sel_inv.selected_reason = (
        f"Paired with {sel_tgt.method} target for best structural R/R ({rr_val})"
    )
    return sel_tgt, sel_inv


def _compute_risk_label(rr: Optional[float], inv_dist: Optional[float], plan_type: RiskPlanType) -> RiskLabel:
    if rr is None or plan_type == "unavailable":
        return "NO_VALID_PLAN"
    if inv_dist is not None and inv_dist > INVALIDATION_RISK_BAD_PCT:
        return "BAD_RISK"
    if rr >= GOOD_RR:
        return "GOOD_RISK"
    if rr >= MIN_RR:
        return "ACCEPTABLE_RISK"
    if rr >= 1.0:
        return "WEAK_RISK"
    return "BAD_RISK"


def _indicator_structure_available(indicators: IndicatorSnapshot, price: float, bias: str) -> bool:
    """True when snapshot alone exposes usable structural levels (no OHLCV required)."""
    if price <= 0:
        return False
    if bias == "long":
        return any(
            lvl > price
            for lvl in (
                indicators.resistance,
                indicators.pivot_r1,
                indicators.keltner_upper,
            )
            if lvl and lvl > 0
        ) or any(
            lvl < price
            for lvl in (
                indicators.support,
                indicators.pivot_s1,
                indicators.ema_20,
                indicators.ema_50,
                indicators.ema_200,
            )
            if lvl and lvl > 0
        )
    if bias == "short":
        return any(
            lvl < price
            for lvl in (
                indicators.support,
                indicators.pivot_s1,
                indicators.keltner_lower,
            )
            if lvl and lvl > 0
        ) or any(
            lvl > price
            for lvl in (
                indicators.resistance,
                indicators.ema_20,
                indicators.ema_50,
            )
            if lvl and lvl > 0
        )
    return False


def build_deep_risk_plan(
    record: Dict[str, Any],
    indicators: IndicatorSnapshot,
    *,
    df: Optional[pd.DataFrame] = None,
    patterns: Optional[List[PatternMatch]] = None,
) -> DeepRiskPlanResult:
    sym = str(record.get("ticker") or "").upper()
    price = float(indicators.price or record.get("current_price") or 0)
    if price <= 0:
        result = DeepRiskPlanResult(
            unavailable_reason=f"{NO_STRUCTURAL_PLAN} — current price missing or non-positive",
            risk_label="NO_VALID_PLAN",
        )
        _append_block(result, BLOCK_INSUFFICIENT_OHLCV)
        result.next_research_action = f"python main.py datafill-run --tickers {sym} --safe"
        return result

    trade_bias = str(record.get("trade_bias") or "watch").lower()
    data_status = str(record.get("data_status") or "OK")
    effective_bias, plan_type_hint, bias_reason = resolve_effective_bias(record, indicators)

    ohlcv_missing = df is None or df.empty
    if ohlcv_missing and not _indicator_structure_available(indicators, price, effective_bias):
        result = DeepRiskPlanResult(
            entry_reference_price=round(price, 2),
            trade_bias=trade_bias,
            effective_bias=effective_bias,
            unavailable_reason=f"{NO_STRUCTURAL_PLAN} — insufficient OHLCV for structure",
            risk_label="NO_VALID_PLAN",
            risk_plan_type=plan_type_hint if plan_type_hint != "promotable" else "unavailable",
            analyst_target=_extract_analyst_target(record),
        )
        _append_block(result, BLOCK_INSUFFICIENT_OHLCV)
        result.next_research_action = f"python main.py cache-ohlcv --tickers {sym} --period 6mo"
        return result

    if ohlcv_missing:
        df = None

    chart_ctx = _load_chart_context(sym)

    result = DeepRiskPlanResult(
        entry_reference_price=round(price, 2),
        trade_bias=trade_bias,
        effective_bias=effective_bias,
        analyst_target=_extract_analyst_target(record),
    )

    if chart_ctx.get("volume_spike"):
        result.volume_confirmation = "elevated"
    elif chart_ctx.get("relative_volume"):
        result.volume_confirmation = "confirmed" if float(chart_ctx["relative_volume"]) >= 1.0 else "weak"
    result.trend_alignment = chart_ctx.get("trend_label") or str(indicators.trend or "unknown")

    if _trend_conflicts(record, indicators, effective_bias):
        _append_block(result, BLOCK_CONFLICTING_TREND)

    if effective_bias == "neutral":
        result.risk_plan_type = plan_type_hint
        _set_no_plan(result, bias_reason)
        _append_block(result, BLOCK_WEAK_STRUCTURE)
        result.next_research_action = f"python main.py diagnose-risk-plan --tickers {sym} --latest"
        return result

    if plan_type_hint == "diagnostic_only":
        _append_block(result, BLOCK_WEAK_STRUCTURE)

    if data_status == "BAD_DATA":
        result.risk_plan_type = "unavailable"
        result.unavailable_reason = f"{NO_STRUCTURAL_PLAN} — price data BAD_DATA"
        result.risk_label = "BAD_RISK"
        _append_block(result, BLOCK_INSUFFICIENT_OHLCV)
        result.next_research_action = f"python main.py diagnose-price-data --tickers {sym} --latest"
        return result

    backtest_ok = _backtest_allows_pattern(record)
    tgt_cands = build_target_candidates(
        indicators, effective_bias, df, patterns, backtest_ok=backtest_ok, price=price
    )
    inv_cands = build_invalidation_candidates(indicators, effective_bias, df, price=price)
    result.target_candidates = tgt_cands
    result.invalidation_candidates = inv_cands

    structural_tgt = [c for c in tgt_cands if c.source in ("structure", "pattern_measured_move") and c.usable_for_rr]
    structural_inv = [c for c in inv_cands if c.source in ("structure", "pattern_measured_move", "ema") and c.usable_for_rr]
    if not structural_tgt and not structural_inv:
        _append_block(result, BLOCK_WEAK_STRUCTURE)

    sel_tgt, sel_inv = _select_best_pair(tgt_cands, inv_cands, price=price, bias=effective_bias)

    if not sel_tgt:
        reasons = []
        if effective_bias == "long":
            reasons.append("no resistance above price")
        else:
            reasons.append("no support below price for bearish target")
        if not backtest_ok:
            reasons.append("backtest insufficient — pattern target skipped")
        result.risk_plan_type = plan_type_hint if plan_type_hint != "promotable" else "watchlist_only"
        _set_no_plan(result, "; ".join(reasons) or "no valid target candidate")
        _append_block(result, BLOCK_MISSING_TARGET)
        result.next_research_action = f"python main.py chart-watch --ticker {sym} --timeframes 1D --safe"
        return result

    if not sel_inv:
        detail = (
            "no valid support below price" if effective_bias == "long" else "no valid resistance above price"
        )
        result.risk_plan_type = plan_type_hint if plan_type_hint != "promotable" else "watchlist_only"
        _set_no_plan(result, detail)
        _append_block(result, BLOCK_MISSING_INVALIDATION)
        result.next_research_action = f"python main.py chart-watch --ticker {sym} --timeframes 1D --safe"
        return result

    result.target_price = sel_tgt.price
    result.target_source = sel_tgt.method
    result.invalidation_price = sel_inv.price
    result.invalidation_source = sel_inv.method
    result.target_quality = _quality_from_source(sel_tgt.source, sel_tgt.confidence)
    result.invalidation_quality = _quality_from_source(sel_inv.source, sel_inv.confidence)
    result.structure_confidence = _structure_confidence_label(sel_tgt.source, sel_inv.source)
    result.invalidation_distance_pct = sel_inv.distance_pct
    result.stop_logic = f"Invalidation at {sel_inv.method} {sel_inv.price:.2f}"

    risk = abs(price - sel_inv.price)
    reward = abs(sel_tgt.price - price)
    if risk > 0:
        rr = round(reward / risk, 2)
        result.estimated_rr = rr
        result.upside_pct = round(reward / price * 100, 2)
        result.downside_pct = round(risk / price * 100, 2)

    result.risk_label = _compute_risk_label(result.estimated_rr, result.invalidation_distance_pct, plan_type_hint)

    if plan_type_hint == "diagnostic_only":
        result.risk_plan_type = "diagnostic_only"
        _append_block(result, BLOCK_WEAK_STRUCTURE)
    elif plan_type_hint == "promotable" and trade_bias in ("long", "short"):
        if result.risk_label in ("GOOD_RISK", "ACCEPTABLE_RISK") and data_status == "OK":
            if BLOCK_CONFLICTING_TREND not in result.block_reasons:
                result.risk_plan_type = "promotable"
            else:
                result.risk_plan_type = "watchlist_only"
        elif result.risk_label == "WEAK_RISK":
            result.risk_plan_type = "watchlist_only"
            _append_block(result, BLOCK_RR_BELOW)
        else:
            result.risk_plan_type = "watchlist_only"
    elif plan_type_hint == "watchlist_only":
        result.risk_plan_type = "watchlist_only"
        if trade_bias not in ("long", "short"):
            _append_block(result, BLOCK_WEAK_STRUCTURE)
    else:
        result.risk_plan_type = plan_type_hint

    if sel_tgt.source == "atr_fallback" or sel_inv.source == "atr_fallback":
        if result.risk_plan_type == "promotable":
            result.risk_plan_type = "watchlist_only"
        _append_block(result, BLOCK_WEAK_STRUCTURE)

    if result.invalidation_distance_pct is not None and result.invalidation_distance_pct > INVALIDATION_RISK_BAD_PCT:
        _append_block(result, BLOCK_INV_TOO_WIDE)

    if result.risk_label == "BAD_RISK":
        if result.estimated_rr is not None and result.estimated_rr < MIN_RR:
            _append_block(result, BLOCK_RR_BELOW)
        if result.invalidation_distance_pct is not None and result.invalidation_distance_pct > INVALIDATION_RISK_WARN_PCT:
            _append_block(result, BLOCK_INV_TOO_WIDE)

    if result.risk_plan_type == "promotable":
        result.next_research_action = f"python main.py diagnose-promotion-path --ticker {sym} --latest"
    elif result.target_price:
        result.next_research_action = f"python main.py diagnose-risk-plan --tickers {sym} --latest"
    else:
        result.next_research_action = f"python main.py build-risk-plans --tickers {sym} --latest"

    return result


def apply_deep_risk_plan_to_record(record: Dict[str, Any], plan: DeepRiskPlanResult) -> Dict[str, Any]:
    rp = plan.to_risk_plan_dict()
    existing = dict(record.get("risk_plan") or {})
    record["risk_plan"] = {**existing, **rp}
    record["target_price"] = plan.target_price
    record["invalidation_price"] = plan.invalidation_price
    record["estimated_rr"] = plan.estimated_rr
    record["risk_plan_type"] = plan.risk_plan_type
    record["risk_label"] = plan.risk_label
    record["effective_bias"] = plan.effective_bias
    record["risk_status"] = "BAD_RISK" if plan.risk_label == "BAD_RISK" else "WARNING" if plan.risk_plan_type == "watchlist_only" else "OK"
    reports = dict(record.get("analyst_reports") or {})
    risk_desk = dict(reports.get("risk") or {})
    risk_desk["risk_label"] = plan.risk_label
    reports["risk"] = risk_desk
    record["analyst_reports"] = reports
    record["trade_allowed"] = rp.get("trade_allowed", False)
    record["trade_allowed_label"] = "YES" if record["trade_allowed"] else "NO"
    if plan.unavailable_reason:
        record["risk_plan_unavailable_reason"] = plan.unavailable_reason
    if plan.block_reasons:
        record["block_reasons"] = list(plan.block_reasons)
        if not record["trade_allowed"]:
            record["trade_block_reason"] = "; ".join(plan.block_reasons)
    return record


def diagnose_risk_plan_for_record(
    record: Dict[str, Any],
    *,
    refresh_ohlcv: bool = False,
) -> Dict[str, Any]:
    """Full diagnostic payload for one ticker."""
    from src.data_fetchers.ohlcv_cache import fetch_with_cache
    from src.processors.indicators import IndicatorEngine
    from src.processors.patterns import PatternEngine

    sym = str(record.get("ticker") or "").upper()
    df, fetch_info = fetch_with_cache(sym, "6mo", "1d", prefer_cache=not refresh_ohlcv)
    engine = IndicatorEngine()
    patterns: List[PatternMatch] = []
    if df is not None and not df.empty:
        indicators = engine.calculate(df, sym)
        patterns = PatternEngine().detect(df, sym)
    else:
        indicators = engine._default_snapshot(sym, "1D")

    plan = build_deep_risk_plan(record, indicators, df=df, patterns=patterns)
    levels = record.get("key_levels") or {}
    return {
        "ticker": sym,
        "current_price": plan.entry_reference_price or record.get("current_price"),
        "bias": record.get("trade_bias"),
        "effective_bias": plan.effective_bias,
        "price_data_status": record.get("data_status"),
        "support_levels": levels.get("support") or ([indicators.support] if indicators.support else []),
        "resistance_levels": levels.get("resistance") or ([indicators.resistance] if indicators.resistance else []),
        "atr": indicators.atr,
        "ema_20": indicators.ema_20,
        "ema_50": indicators.ema_50,
        "ema_200": indicators.ema_200,
        "swing_high": _recent_swing_high(df, indicators.price) if df is not None else None,
        "swing_low": _recent_swing_low(df, indicators.price) if df is not None else None,
        "detected_patterns": [p.pattern for p in patterns[:5]],
        "backtest_label": record.get("historical_dependability_label"),
        "target_candidates": [c.to_dict() for c in plan.target_candidates],
        "invalidation_candidates": [c.to_dict() for c in plan.invalidation_candidates],
        "selected_target": plan.target_price,
        "selected_invalidation": plan.invalidation_price,
        "estimated_rr": plan.estimated_rr,
        "risk_label": plan.risk_label,
        "risk_plan_type": plan.risk_plan_type,
        "analyst_target": plan.analyst_target,
        "unavailable_reason": plan.unavailable_reason,
        "block_reasons": list(plan.block_reasons),
        "structure_confidence": plan.structure_confidence,
        "volume_confirmation": plan.volume_confirmation,
        "trend_alignment": plan.trend_alignment,
        "next_research_action": plan.next_research_action,
        "ohlcv_source": fetch_info.get("source"),
        "next_command": plan.next_research_action or f"python main.py build-risk-plans --ticker {sym} --latest",
    }
