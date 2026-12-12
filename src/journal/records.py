"""
Build strategy/rules.md-shaped records from rules grader output.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch
from src.processors.price_sanity import PriceGateResult, apply_price_gate_to_record
from src.processors.risk_plan import compute_risk_plan, apply_risk_plan_to_record
from src.scoring.rules_grader import RulesGradeResult

GRADE_RANK = {"A": 4, "B": 3, "C": 2, "No Trade": 1, "avoid": 0, "watch": 1}


def grade_rank(setup_label: str) -> int:
    return GRADE_RANK.get(setup_label, 0)


def _rolling_low(df, period: int) -> Optional[float]:
    if df is None or getattr(df, "empty", True):
        return None
    lows = df["Low"].values if "Low" in df.columns else None
    if lows is None or len(lows) < 2:
        return None
    window = min(period, len(lows))
    return round(float(np.min(lows[-window:])), 2)


def _sentiment_status(sentiment: Optional[dict]) -> str:
    if not sentiment:
        return "missing"
    return sentiment.get("data_status", "missing")


def _market_data_status(indicators: IndicatorSnapshot) -> str:
    if indicators.price <= 0 or indicators.date == "N/A":
        return "missing"
    return "available"


def grade_to_decision(setup_grade: str, bias: str) -> str:
    if setup_grade == "No Trade":
        return "avoid"
    if setup_grade == "C":
        return "watch"
    if setup_grade in ("A", "B") and bias in ("long", "short"):
        return "paper_trade"
    if setup_grade in ("A", "B"):
        return "research_more"
    return "research_more"


def build_ticker_record(
    rules: RulesGradeResult,
    indicators: IndicatorSnapshot,
    *,
    patterns: Optional[List[PatternMatch]] = None,
    sentiment: Optional[dict] = None,
    macro_ctx: Optional[dict] = None,
    legacy_grade: Optional[str] = None,
    fair_value_gaps: Optional[List[str]] = None,
    ml_research: Optional[dict] = None,
    scan_group: Optional[str] = None,
    market_data_status: Optional[str] = None,
    price_gate: Optional[PriceGateResult] = None,
    df=None,
) -> Dict:
    """
    Produce one watchlist/journal entry aligned with strategy/rules.md JSON schema.
    """
    patterns = patterns or []
    pattern_names = [p.pattern for p in patterns if p.confidence > 0.5]

    key_support = [indicators.support] if indicators.support > 0 else []
    key_resistance = [indicators.resistance] if indicators.resistance > 0 else []

    record = {
        "ticker": rules.ticker,
        "scan_group": scan_group or "other",
        "data_sources": {
            "market_data": market_data_status or _market_data_status(indicators),
            "fundamentals": "missing",
            "news": _sentiment_status(sentiment),
            "earnings": "missing",
        },
        "data_confidence_score": rules.data_confidence_score,
        "primary_trend": rules.primary_trend,
        "market_phase": rules.market_phase,
        "key_levels": {
            "support": key_support,
            "resistance": key_resistance,
            "liquidity_zones": [],
            "fair_value_gaps": fair_value_gaps or [],
            "order_blocks": [],
        },
        "technical_features": {
            "ema_20": indicators.ema_20 if indicators.ema_20 else None,
            "ema_50": indicators.ema_50 if indicators.ema_50 else None,
            "ema_200": indicators.ema_200 if indicators.ema_200 else None,
            "rsi": indicators.rsi,
            "atr": indicators.atr if indicators.atr else None,
            "volume_confirmation": rules.volume_confirmation,
            "volume_regime": indicators.volume_regime,
            "trend_strength": indicators.trend_strength,
            "obv_trend": indicators.obv_trend,
            "low_20d": indicators.support if indicators.support > 0 else _rolling_low(df, 20),
            "low_50d": _rolling_low(df, 50),
            "low_200d": _rolling_low(df, 200),
        },
        "fundamental_score": {
            "cash_debt": 0,
            "revenue_growth": 0,
            "operating_margin": 0,
            "moat": 0,
            "secular_trend": 0,
            "story_mismatch": 0,
            "total": 0,
        },
        "setup_label": rules.setup_grade,
        "trade_bias": rules.bias,
        "risk_plan": {
            "max_loss": rules.max_loss_per_share,
            "invalidation_price": rules.invalidation_level,
            "position_size": None,
            "stop_logic": rules.reasons[-1] if rules.reasons else "",
        },
        "risk_warning": rules.risk_warning,
        "decision": grade_to_decision(rules.setup_grade, rules.bias),
        "reason": "; ".join(rules.reasons),
        "patterns": pattern_names,
        "macro_context": macro_ctx.get("context", "neutral") if macro_ctx else "neutral",
        "legacy_grade": legacy_grade,
        "legacy_grade_note": "Excel compatibility only — use setup_label for decisions",
        "rules_metadata": {
            "phase_aligned": rules.phase_aligned,
            "price_action_confirmed": rules.price_action_confirmed,
            "counter_trend": rules.counter_trend,
            "reversal_setup": rules.reversal_setup,
            "max_loss_defined": rules.max_loss_defined,
        },
    }

    if ml_research is not None:
        record["ml_research"] = ml_research

    if price_gate is not None:
        apply_price_gate_to_record(record, price_gate)
    else:
        record["data_status"] = "OK"
        record["data_warnings"] = []
        record["price_source"] = "yahoo_auto_adjust_close"
        record["latest_close"] = indicators.price
        record["current_price"] = indicators.price
        record["invalidation_distance_pct"] = None

    stop_logic = rules.reasons[-1] if rules.reasons else ""
    risk_plan = compute_risk_plan(
        rules,
        indicators,
        setup_label=record["setup_label"],
        trade_bias=record["trade_bias"],
        data_status=record.get("data_status", "OK"),
        invalidation_distance_pct=record.get("invalidation_distance_pct"),
        df=df,
        patterns=patterns,
    )
    apply_risk_plan_to_record(record, risk_plan, stop_logic=risk_plan.stop_logic or stop_logic)

    return record
