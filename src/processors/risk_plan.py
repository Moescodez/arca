"""
Paper risk plan and position sizing (Phase 10 / 10.5 / 11).

Research / decision-support only — computes suggested sizing but never
submits orders or connects to any trading API.

Phase 10.5 separates data quality (price/OHLCV) from risk quality (invalidation,
R/R, sizing). Phase 11 improves structure-based invalidation and targets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional

import pandas as pd

from configs.settings import (
    MAX_POSITION_EXPOSURE_PCT,
    MAX_RISK_PER_TRADE_PCT,
    MIN_RR,
    PAPER_ACCOUNT_SIZE,
)
from src.processors.indicators import IndicatorSnapshot
from src.processors.patterns import PatternMatch
from src.processors.price_sanity import (
    INVALIDATION_RISK_WARN_PCT,
    invalidation_distance_pct as calc_invalidation_distance_pct,
)
from src.processors.trade_levels import LevelSelection, select_trade_levels
from src.scoring.rules_grader import RulesGradeResult

RESEARCH_ONLY_NOTE = "Paper research only — no live execution"
MIN_POSITION_VALUE = 1.0

RiskStatus = Literal["OK", "WARNING", "BAD_RISK"]


@dataclass
class RiskPlanResult:
    complete: bool = False
    risk_status: RiskStatus = "OK"
    current_price: Optional[float] = None
    invalidation_level: Optional[float] = None
    invalidation_source: str = "missing"
    invalidation_quality: str = "MISSING"
    invalidation_distance_pct: Optional[float] = None
    max_loss_per_share: Optional[float] = None
    max_dollar_risk: float = 0.0
    suggested_position_value: float = 0.0
    suggested_shares: float = 0.0
    target_price: Optional[float] = None
    target_source: str = "missing"
    target_quality: str = "MISSING"
    risk_reward_ratio: Optional[float] = None
    rr_quality: str = "BAD"
    trade_allowed: bool = False
    block_reasons: List[str] = field(default_factory=list)
    paper_account_size: float = PAPER_ACCOUNT_SIZE
    stop_logic: str = ""

    def to_risk_plan_dict(self) -> Dict:
        return {
            "complete": self.complete,
            "risk_status": self.risk_status,
            "research_only": True,
            "note": RESEARCH_ONLY_NOTE,
            "paper_account_size": round(self.paper_account_size, 2),
            "max_risk_per_trade_pct": MAX_RISK_PER_TRADE_PCT,
            "max_position_exposure_pct": MAX_POSITION_EXPOSURE_PCT,
            "min_rr": MIN_RR,
            "current_price": self.current_price,
            "invalidation_price": self.invalidation_level,
            "invalidation_level": self.invalidation_level,
            "invalidation_source": self.invalidation_source,
            "invalidation_quality": self.invalidation_quality,
            "invalidation_distance_pct": self.invalidation_distance_pct,
            "max_loss": self.max_loss_per_share,
            "max_dollar_risk": round(self.max_dollar_risk, 2),
            "position_value": round(self.suggested_position_value, 2),
            "suggested_shares": round(self.suggested_shares, 4),
            "target_price": self.target_price,
            "target_source": self.target_source,
            "target_quality": self.target_quality,
            "risk_reward_ratio": self.risk_reward_ratio,
            "rr_ratio": self.risk_reward_ratio,
            "estimated_rr": self.risk_reward_ratio,
            "rr_quality": self.rr_quality,
            "trade_allowed": self.trade_allowed,
            "block_reasons": list(self.block_reasons),
            "stop_logic": self.stop_logic,
        }


def _derive_risk_status(blocks: List[str], data_status: str) -> RiskStatus:
    if data_status == "BAD_DATA":
        return "BAD_RISK"
    if not blocks:
        return "OK"
    if any(
        "invalidation distance too far" in b
        or "R/R" in b
        or "max loss" in b.lower()
        or "invalidation level missing" in b
        or "target price missing" in b
        or "position size too small" in b
        for b in blocks
    ):
        return "BAD_RISK"
    if any("data_status" in b or "setup grade" in b or "bias" in b for b in blocks):
        return "WARNING"
    return "BAD_RISK"


def _apply_levels(plan: RiskPlanResult, levels: LevelSelection) -> None:
    plan.invalidation_level = levels.invalidation_level
    plan.invalidation_source = levels.invalidation_source
    plan.invalidation_quality = levels.invalidation_quality
    plan.invalidation_distance_pct = levels.invalidation_distance_pct
    plan.max_loss_per_share = levels.max_loss_per_share
    plan.target_price = levels.target_price
    plan.target_source = levels.target_source
    plan.target_quality = levels.target_quality
    plan.risk_reward_ratio = levels.risk_reward_ratio
    plan.rr_quality = levels.rr_quality
    plan.stop_logic = levels.stop_logic


def compute_risk_plan(
    rules: RulesGradeResult,
    indicators: IndicatorSnapshot,
    *,
    setup_label: str,
    trade_bias: str,
    data_status: str,
    invalidation_distance_pct: Optional[float] = None,
    account_size: Optional[float] = None,
    df: Optional[pd.DataFrame] = None,
    patterns: Optional[List[PatternMatch]] = None,
) -> RiskPlanResult:
    """
    Build a paper risk plan from rules output and validated price data.

    Does not place trades — ``trade_allowed`` is an advisory gate only.
    """
    plan = RiskPlanResult(paper_account_size=account_size or PAPER_ACCOUNT_SIZE)
    blocks: List[str] = []

    entry = indicators.price if indicators.price > 0 else None
    plan.current_price = entry

    levels = select_trade_levels(indicators, trade_bias, df=df, patterns=patterns)
    _apply_levels(plan, levels)

    if invalidation_distance_pct is not None:
        plan.invalidation_distance_pct = invalidation_distance_pct

    max_dollar_risk = plan.paper_account_size * (MAX_RISK_PER_TRADE_PCT / 100.0)
    max_exposure = plan.paper_account_size * (MAX_POSITION_EXPOSURE_PCT / 100.0)
    plan.max_dollar_risk = max_dollar_risk

    if data_status != "OK":
        blocks.append(f"data_status is {data_status} (requires OK)")

    if setup_label not in ("A", "B"):
        blocks.append(f"setup grade {setup_label} is not A or B")

    if trade_bias not in ("long", "short"):
        blocks.append(f"bias {trade_bias} is not actionable long/short")

    if not plan.max_loss_per_share or plan.max_loss_per_share <= 0:
        blocks.append("max loss per share not defined")

    if plan.invalidation_level is None:
        blocks.append("invalidation level missing")

    if plan.invalidation_distance_pct is not None:
        if plan.invalidation_distance_pct > INVALIDATION_RISK_WARN_PCT:
            blocks.append(
                f"invalidation distance too far ({plan.invalidation_distance_pct:.1f}% > "
                f"{INVALIDATION_RISK_WARN_PCT:.0f}%)"
            )

    if plan.target_price is None:
        blocks.append("target price missing — cannot calculate R/R")
    elif entry and plan.max_loss_per_share and plan.max_loss_per_share > 0:
        reward = abs(plan.target_price - entry)
        plan.risk_reward_ratio = round(reward / plan.max_loss_per_share, 2)
        if plan.risk_reward_ratio >= MIN_RR:
            plan.rr_quality = "GOOD"
        elif plan.risk_reward_ratio >= 1.0:
            plan.rr_quality = "WEAK"
        else:
            plan.rr_quality = "BAD"
        if plan.risk_reward_ratio < MIN_RR:
            blocks.append(f"R/R {plan.risk_reward_ratio:.2f} below minimum {MIN_RR}")
    elif trade_bias in ("long", "short"):
        blocks.append("risk/reward ratio could not be calculated")

    if entry and plan.max_loss_per_share and plan.max_loss_per_share > 0:
        shares_by_risk = max_dollar_risk / plan.max_loss_per_share
        value_by_risk = shares_by_risk * entry
        plan.suggested_position_value = min(value_by_risk, max_exposure)
        plan.suggested_shares = plan.suggested_position_value / entry if entry > 0 else 0.0
        plan.complete = True
        if plan.suggested_position_value < MIN_POSITION_VALUE:
            blocks.append("position size too small for paper account risk settings")
    else:
        plan.suggested_position_value = 0.0
        plan.suggested_shares = 0.0

    plan.block_reasons = blocks
    plan.risk_status = _derive_risk_status(blocks, data_status)
    plan.trade_allowed = (
        plan.complete
        and data_status == "OK"
        and len(blocks) == 0
    )
    return plan


def apply_risk_plan_to_record(record: Dict, plan: RiskPlanResult, stop_logic: str = "") -> Dict:
    """Merge computed risk plan into journal/watchlist record."""
    rp = plan.to_risk_plan_dict()
    existing = record.get("risk_plan") or {}
    rp["stop_logic"] = stop_logic or existing.get("stop_logic", "")
    record["risk_plan"] = {**existing, **rp}
    record["risk_status"] = plan.risk_status
    record["invalidation_distance_pct"] = plan.invalidation_distance_pct
    record["invalidation_source"] = plan.invalidation_source
    record["invalidation_quality"] = plan.invalidation_quality
    record["target_source"] = plan.target_source
    record["target_quality"] = plan.target_quality
    record["rr_quality"] = plan.rr_quality
    record["block_reasons"] = list(plan.block_reasons)
    record["trade_allowed"] = plan.trade_allowed
    record["trade_allowed_label"] = "YES" if plan.trade_allowed else "NO"
    if not plan.trade_allowed and plan.block_reasons:
        record["trade_block_reason"] = "; ".join(plan.block_reasons)
    return record
