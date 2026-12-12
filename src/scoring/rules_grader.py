"""
Rules-based setup grader (Phase 2).

Evaluates setups in strict priority order from strategy/rules.md:
1. Primary trend
2. Market phase
3. Price action
4. Volume confirmation
5. Risk / invalidation

Grades: A, B, C, No Trade
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Literal, Optional

from src.processors.indicators import IndicatorSnapshot
from src.processors.htf_structure import HTFStructure
from src.processors.patterns import PatternMatch
from src.scoring.phase_classifier import (
    classify_market_phase,
    normalize_primary_trend,
    phase_aligns_with_trend,
)

SetupGrade = Literal["A", "B", "C", "No Trade"]
TradeBias = Literal["long", "short", "neutral", "watch"]
VolumeConfirmation = Literal["yes", "no", "unclear"]


@dataclass
class RulesGradeResult:
    ticker: str
    primary_trend: str
    market_phase: str
    bias: str
    setup_grade: str
    reasons: List[str] = field(default_factory=list)
    invalidation_level: Optional[float] = None
    max_loss_defined: bool = False
    max_loss_per_share: Optional[float] = None
    volume_confirmation: str = "unclear"
    risk_warning: str = ""
    data_confidence_score: float = 0.0
    price_action_confirmed: bool = False
    phase_aligned: bool = False
    counter_trend: bool = False
    reversal_setup: bool = False

    def to_dict(self) -> Dict:
        return asdict(self)


class RulesGrader:
    """
    Official rules grader aligned with strategy/rules.md.

    Research and decision-support only — no execution or ML.
    """

    def grade(
        self,
        indicators: IndicatorSnapshot,
        *,
        htf: Optional[HTFStructure] = None,
        patterns: Optional[List[PatternMatch]] = None,
        macro_ctx: Optional[dict] = None,
        sentiment_data: Optional[dict] = None,
        data_status: Optional[dict] = None,
        account_equity: float = 100_000.0,
    ) -> RulesGradeResult:
        ticker = indicators.ticker
        patterns = patterns or []
        data_status = data_status or {}
        reasons: List[str] = []

        primary_trend = normalize_primary_trend(indicators)
        market_phase = classify_market_phase(indicators, primary_trend, htf)
        phase_aligned = phase_aligns_with_trend(primary_trend, market_phase)

        if indicators.price <= 0 or indicators.date == "N/A":
            return RulesGradeResult(
                ticker=ticker,
                primary_trend=primary_trend,
                market_phase=market_phase,
                bias="watch",
                setup_grade="No Trade",
                reasons=["Insufficient market data for grading"],
                max_loss_defined=False,
                volume_confirmation="unclear",
                risk_warning="Missing OHLCV data — do not trade",
                data_confidence_score=0.0,
                phase_aligned=phase_aligned,
            )

        if primary_trend == "sideways" and indicators.trend_strength < 0.35:
            reasons.append("Primary trend is sideways with low trend strength")

        price_action_ok, pa_reason = self._price_action_confirmed(indicators, primary_trend, patterns)
        price_action_conflict = "conflicts with" in pa_reason
        if pa_reason:
            reasons.append(pa_reason)

        volume_conf = self._volume_confirmation(indicators, primary_trend)
        if volume_conf == "yes":
            reasons.append("Volume confirms price direction")
        elif volume_conf == "no":
            reasons.append("Low volume — move lacks confirmation")
        else:
            reasons.append("Volume confirmation unclear")

        bias = self._trade_bias(primary_trend, market_phase, phase_aligned, price_action_ok)
        reversal_setup = indicators.rsi_divergence in ("bullish", "bearish")
        counter_trend = self._is_counter_trend(primary_trend, bias)

        invalidation, max_loss_per_share, stop_logic, max_loss_defined = self._risk_plan(
            indicators, bias
        )

        inv_warning, inv_sane = self._validate_invalidation(
            indicators.price, invalidation, indicators.atr, bias
        )

        data_confidence, confidence_notes = self._data_confidence(
            indicators,
            htf,
            macro_ctx,
            sentiment_data,
            data_status,
            primary_trend=primary_trend,
            market_phase=market_phase,
            max_loss_defined=max_loss_defined,
            invalidation_level=invalidation,
            invalidation_sane=inv_sane,
        )

        risk_warning = self._risk_warnings(
            indicators, macro_ctx, volume_conf, counter_trend, reversal_setup, max_loss_defined
        )
        extra_warnings = [w for w in (inv_warning, confidence_notes) if w]
        if extra_warnings:
            risk_warning = "; ".join(filter(None, [risk_warning] + extra_warnings))

        setup_grade, grade_reasons = self._assign_grade(
            primary_trend=primary_trend,
            phase_aligned=phase_aligned,
            price_action_ok=price_action_ok,
            price_action_conflict=price_action_conflict,
            volume_conf=volume_conf,
            max_loss_defined=max_loss_defined,
            counter_trend=counter_trend,
            reversal_setup=reversal_setup,
            trend_strength=indicators.trend_strength,
            bias=bias,
        )
        reasons.extend(grade_reasons)

        if stop_logic and max_loss_defined:
            reasons.append(stop_logic)

        if setup_grade == "C":
            bias = "watch"
        if setup_grade == "No Trade":
            bias = "neutral" if primary_trend == "sideways" else bias

        return RulesGradeResult(
            ticker=ticker,
            primary_trend=primary_trend,
            market_phase=market_phase,
            bias=bias,
            setup_grade=setup_grade,
            reasons=reasons,
            invalidation_level=round(invalidation, 2) if invalidation is not None else None,
            max_loss_defined=max_loss_defined,
            max_loss_per_share=round(max_loss_per_share, 2) if max_loss_per_share else None,
            volume_confirmation=volume_conf,
            risk_warning=risk_warning,
            data_confidence_score=round(data_confidence, 2),
            price_action_confirmed=price_action_ok,
            phase_aligned=phase_aligned,
            counter_trend=counter_trend,
            reversal_setup=reversal_setup,
        )

    def _data_confidence(
        self,
        indicators: IndicatorSnapshot,
        htf: Optional[HTFStructure],
        macro_ctx: Optional[dict],
        sentiment_data: Optional[dict],
        data_status: dict,
        *,
        primary_trend: str = "sideways",
        market_phase: str = "unknown",
        max_loss_defined: bool = False,
        invalidation_level: Optional[float] = None,
        invalidation_sane: bool = True,
    ) -> tuple[float, str]:
        """Weighted confidence score (0–1) reflecting data completeness."""
        weights = {
            "candles": 0.18,
            "volume": 0.12,
            "trend": 0.14,
            "phase": 0.10,
            "invalidation": 0.14,
            "risk_plan": 0.10,
            "sentiment": 0.08,
            "macro": 0.06,
        }
        earned = 0.0
        notes: List[str] = []

        market_status = data_status.get("market_data", "available")
        if indicators.price > 0 and indicators.date != "N/A":
            earned += weights["candles"]
        if market_status == "stale":
            notes.append("Price data may be stale")
        elif market_status == "missing":
            notes.append("Market data missing")

        if indicators.obv != 0 or indicators.volume_regime != "normal":
            earned += weights["volume"]

        if primary_trend != "sideways" and indicators.trend_strength >= 0.35:
            earned += weights["trend"]
        elif indicators.ema_20 > 0 and indicators.ema_200 > 0:
            earned += weights["trend"] * 0.5

        if market_phase and market_phase != "unknown":
            earned += weights["phase"]

        if invalidation_level is not None and invalidation_sane:
            earned += weights["invalidation"]
        elif invalidation_level is not None:
            earned += weights["invalidation"] * 0.4

        if max_loss_defined:
            earned += weights["risk_plan"]

        if sentiment_data and sentiment_data.get("data_status") == "available":
            earned += weights["sentiment"]

        if macro_ctx and macro_ctx.get("vix") is not None:
            earned += weights["macro"]

        notes.append("Company/catalyst data partial — verify manually")

        score = max(0.0, min(1.0, earned))
        warning = "; ".join(notes) if notes else ""
        return score, warning

    def _validate_invalidation(
        self,
        price: float,
        invalidation: Optional[float],
        atr: float,
        bias: str,
    ) -> tuple[str, bool]:
        """Sanity-check invalidation distance from current price."""
        if price <= 0 or invalidation is None:
            return "Current price missing — invalidation unreliable", False

        distance = abs(price - invalidation)
        pct = distance / price if price else 0.0

        if distance <= 0:
            return "Invalidation equals current price — verify structure", False

        atr_limit = 4.0 * atr if atr > 0 else price * 0.12
        if pct > 0.15 or distance > atr_limit:
            return (
                f"Invalidation ${invalidation:.2f} is far from price ${price:.2f} "
                f"({pct:.0%} away) — verify structure"
            ), False

        return "", True

    def _price_action_confirmed(
        self,
        indicators: IndicatorSnapshot,
        primary_trend: str,
        patterns: List[PatternMatch],
    ) -> tuple[bool, str]:
        price = indicators.price
        pattern_names = [p.pattern.lower() for p in patterns if p.confidence > 0.5]
        bullish_patterns = any("bottom" in n or "breakout" in n or "cup" in n for n in pattern_names)
        bearish_patterns = any("top" in n or "breakdown" in n for n in pattern_names)

        if primary_trend == "bullish":
            if price < indicators.support and indicators.support > 0:
                return False, "Price below support — conflicts with bullish trend (price action wins)"
            confirmed = (
                (indicators.ema_20 > 0 and price >= indicators.ema_20)
                or (indicators.resistance > 0 and price >= indicators.resistance * 0.995)
                or indicators.rsi_divergence == "bullish"
                or bullish_patterns
            )
            return confirmed, "Price action supports bullish structure" if confirmed else "No bullish price action confirmation"

        if primary_trend == "bearish":
            if price > indicators.resistance and indicators.resistance > 0:
                return False, "Price above resistance — conflicts with bearish trend (price action wins)"
            confirmed = (
                (indicators.ema_20 > 0 and price <= indicators.ema_20)
                or (indicators.support > 0 and price <= indicators.support * 1.005)
                or indicators.rsi_divergence == "bearish"
                or bearish_patterns
            )
            return confirmed, "Price action supports bearish structure" if confirmed else "No bearish price action confirmation"

        # sideways — range context
        in_range = True
        if indicators.support > 0 and indicators.resistance > 0:
            in_range = indicators.support <= price <= indicators.resistance
        return in_range, "Price within defined range" if in_range else "Price outside range — unclear structure"

    def _volume_confirmation(self, indicators: IndicatorSnapshot, primary_trend: str) -> VolumeConfirmation:
        if indicators.volume_regime == "low":
            return "no"
        if indicators.volume_regime == "high":
            if primary_trend == "bullish" and indicators.obv_trend == "rising":
                return "yes"
            if primary_trend == "bearish" and indicators.obv_trend == "falling":
                return "yes"
            return "unclear"
        if primary_trend == "sideways":
            return "unclear"
        if indicators.obv_trend == "rising" and primary_trend == "bullish":
            return "yes"
        if indicators.obv_trend == "falling" and primary_trend == "bearish":
            return "yes"
        return "unclear"

    def _trade_bias(
        self,
        primary_trend: str,
        market_phase: str,
        phase_aligned: bool,
        price_action_ok: bool,
    ) -> TradeBias:
        if primary_trend == "sideways" or not phase_aligned:
            return "neutral"
        if primary_trend == "bullish" and price_action_ok:
            return "long"
        if primary_trend == "bearish" and price_action_ok:
            return "short"
        if primary_trend == "bullish":
            return "watch"
        if primary_trend == "bearish":
            return "watch"
        return "neutral"

    def _is_counter_trend(self, primary_trend: str, bias: str) -> bool:
        return (primary_trend == "bullish" and bias == "short") or (
            primary_trend == "bearish" and bias == "long"
        )

    def _risk_plan(
        self,
        indicators: IndicatorSnapshot,
        bias: str,
    ) -> tuple[Optional[float], Optional[float], str, bool]:
        if indicators.price <= 0 or indicators.atr <= 0:
            return None, None, "", False

        price = indicators.price
        atr = indicators.atr

        if bias == "long":
            structural = indicators.support if indicators.support > 0 else price - 2 * atr
            invalidation = min(structural, price - 2 * atr)
            stop_logic = f"Invalidation below {invalidation:.2f} (support or 2× ATR)"
        elif bias == "short":
            structural = indicators.resistance if indicators.resistance > 0 else price + 2 * atr
            invalidation = max(structural, price + 2 * atr)
            stop_logic = f"Invalidation above {invalidation:.2f} (resistance or 2× ATR)"
        else:
            invalidation = indicators.support if indicators.support > 0 else price - 2 * atr
            stop_logic = f"Watch level near {invalidation:.2f} (research only — no directional bias)"
            max_loss = abs(price - invalidation)
            defined = max_loss > 0
            return invalidation, max_loss, stop_logic, defined

        max_loss = abs(price - invalidation)
        defined = max_loss > 0
        return invalidation, max_loss, stop_logic, defined

    def _risk_warnings(
        self,
        indicators: IndicatorSnapshot,
        macro_ctx: Optional[dict],
        volume_conf: str,
        counter_trend: bool,
        reversal_setup: bool,
        max_loss_defined: bool,
    ) -> str:
        warnings: List[str] = []
        if not max_loss_defined:
            warnings.append("No defined invalidation — grade capped at No Trade")
        if volume_conf == "no":
            warnings.append("Low volume move — unreliable")
        if volume_conf == "unclear":
            warnings.append("Volume does not clearly confirm price")
        if counter_trend and not reversal_setup:
            warnings.append("Trade bias conflicts with primary trend without reversal setup")
        if macro_ctx and macro_ctx.get("vix", 0) > 30:
            warnings.append(f"Elevated VIX ({macro_ctx.get('vix')}) — reduce size")
        if indicators.atr / indicators.price > 0.06 if indicators.price else False:
            warnings.append("High volatility relative to price")
        return "; ".join(warnings)

    def _assign_grade(
        self,
        *,
        primary_trend: str,
        phase_aligned: bool,
        price_action_ok: bool,
        price_action_conflict: bool,
        volume_conf: VolumeConfirmation,
        max_loss_defined: bool,
        counter_trend: bool,
        reversal_setup: bool,
        trend_strength: float,
        bias: str,
    ) -> tuple[SetupGrade, List[str]]:
        grade_reasons: List[str] = []

        if price_action_conflict and not reversal_setup:
            grade_reasons.append("No trade: price action conflicts with primary trend (price wins)")
            return "No Trade", grade_reasons

        if not max_loss_defined and bias in ("long", "short"):
            grade_reasons.append("No trade: invalidation / max loss not defined for actionable bias")
            return "No Trade", grade_reasons

        if counter_trend and not reversal_setup:
            grade_reasons.append("No trade: against primary trend without clear reversal setup")
            return "No Trade", grade_reasons

        if primary_trend == "sideways" and trend_strength < 0.4:
            grade_reasons.append("No trade: unclear sideways trend")
            return "No Trade", grade_reasons

        pillars = {
            "trend": primary_trend != "sideways" or trend_strength >= 0.4,
            "phase": phase_aligned,
            "price_action": price_action_ok,
            "volume": volume_conf == "yes",
            "risk": max_loss_defined,
        }
        passed = sum(pillars.values())
        missing = [k for k, v in pillars.items() if not v]

        if passed == 5:
            grade_reasons.append("Grade A: trend, phase, price action, volume, and risk all aligned")
            return "A", grade_reasons

        if volume_conf == "no" and passed >= 3:
            grade_reasons.append(
                f"Grade C: low volume — cannot confirm move ({passed}/5 pillars otherwise)"
            )
            return "C", grade_reasons

        if passed == 4 and volume_conf == "unclear" and "volume" in missing:
            grade_reasons.append("Grade B: missing volume confirmation only")
            return "B", grade_reasons

        if passed == 4:
            grade_reasons.append(f"Grade B: missing one confirmation ({missing[0]})")
            return "B", grade_reasons

        if passed == 3:
            grade_reasons.append(f"Grade C: watch only — missing {', '.join(missing)}")
            return "C", grade_reasons

        grade_reasons.append(f"No trade: insufficient alignment ({passed}/5 pillars)")
        return "No Trade", grade_reasons


def get_rules_grader() -> RulesGrader:
    """Factory for the official rules grader."""
    return RulesGrader()
