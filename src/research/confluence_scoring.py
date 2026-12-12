"""TERMINAL-4 — confluence score component math and penalties."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[2]

ConfluenceLabel = str  # HIGH_CONFLUENCE_RESEARCH | MODERATE_CONFLUENCE_RESEARCH | LOW_CONFLUENCE_WATCHLIST | BLOCKED_CONFLUENCE | INSUFFICIENT_DATA


def load_confluence_config() -> Dict[str, Any]:
    path = ROOT / "configs" / "confluence.yaml"
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, round(v, 1)))


def _grade_to_score(grade: Optional[str]) -> float:
    if not grade:
        return 40.0
    g = str(grade).upper()
    if g in ("A+", "A"):
        return 90.0
    if g == "B":
        return 70.0
    if g == "C":
        return 45.0
    if g in ("D", "F", "WEAK / PASS", "WEAK"):
        return 25.0
    return 50.0


def score_technical_structure(record: Dict[str, Any]) -> Tuple[float, List[str]]:
    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    grade = record.get("setup_label") or tech.get("technical_grade")
    score = _grade_to_score(grade)
    notes = []
    trend = str(record.get("trend") or tech.get("trend") or "").lower()
    if "bear" in trend:
        notes.append("bearish trend state")
        score -= 15
    elif "bull" in trend:
        notes.append("bullish trend alignment")
    return _clamp(score), notes


def score_risk_plan_quality(record: Dict[str, Any]) -> Tuple[float, List[str], List[str]]:
    rp = record.get("risk_plan") or {}
    blockers: List[str] = []
    if not rp.get("target_price") and not rp.get("invalidation_price"):
        blockers.append("no_valid_risk_plan")
        return 0.0, blockers, ["missing target/invalidation"]
    score = 60.0
    rr = rp.get("estimated_rr") or rp.get("risk_reward_ratio")
    if rr is not None:
        try:
            if float(rr) >= 2.0:
                score += 20
            elif float(rr) >= 1.5:
                score += 10
        except (TypeError, ValueError):
            pass
    if rp.get("risk_label") in ("GOOD_RISK", "ACCEPTABLE_RISK"):
        score += 10
    if rp.get("block_reasons"):
        score -= min(20, len(rp.get("block_reasons") or []) * 5)
    return _clamp(score), blockers, []


def score_strategy_match_component(match: Dict[str, Any]) -> float:
    return _clamp(float(match.get("strategy_match_score") or 0))


def score_pattern_validity(patterns: List[Dict[str, Any]]) -> Tuple[float, List[str]]:
    if not patterns:
        return 45.0, ["no verified patterns"]
    active = [p for p in patterns if str(p.get("status") or "").lower() not in ("invalidated", "expired", "stale")]
    invalidated = [p for p in patterns if str(p.get("status") or "").lower() == "invalidated"]
    if invalidated and not active:
        return 15.0, ["invalidated_pattern"]
    if not active:
        return 30.0, ["patterns not active"]
    avg_conf = sum(float(p.get("confidence") or 0.5) for p in active) / len(active)
    return _clamp(50 + avg_conf * 40), [f"{len(active)} active pattern(s)"]


def score_options_quality(options_match: Optional[Dict[str, Any]]) -> Tuple[float, List[str]]:
    if not options_match:
        return 0.0, ["missing_options_data"]
    label = options_match.get("strategy_label")
    if label == "NO_VALID_OPTIONS_RESEARCH":
        reason = options_match.get("blocker_reason") or "no_valid_contract"
        return 25.0, [reason]
    score = float(options_match.get("options_strategy_match_score") or 0)
    if options_match.get("blocker_reason") == "poor_liquidity":
        return _clamp(score * 0.5), ["poor_liquidity"]
    return _clamp(score), []


def score_fundamentals(record: Dict[str, Any]) -> Tuple[float, List[str]]:
    fund = (record.get("analyst_reports") or {}).get("fundamentals") or {}
    label = fund.get("fundamentals_label") or record.get("fundamentals_label") or ""
    if label in ("Elite Foundation", "Strong Foundation"):
        return 85.0, ["strong fundamentals"]
    if label in ("Good Speculative", "Mixed"):
        return 60.0, []
    if label in ("Weak", "Avoid"):
        return 25.0, ["weak_fundamentals"]
    return 50.0, []


def score_source_quality(record: Dict[str, Any]) -> Tuple[float, List[str]]:
    ds = str(record.get("data_status") or "OK")
    if ds == "BAD_DATA":
        return 10.0, ["stale_price_data"]
    if ds != "OK":
        return 40.0, ["partial source quality"]
    conf = record.get("source_confidence_score")
    if conf is not None:
        try:
            return _clamp(float(conf)), []
        except (TypeError, ValueError):
            pass
    return 70.0, []


def score_earnings_timing(earnings_conf: Optional[Dict[str, Any]]) -> Tuple[float, List[str]]:
    if not earnings_conf:
        return 40.0, ["NO_EARNINGS_DATA"]
    status = earnings_conf.get("earnings_options_status") or "NO_EARNINGS_DATA"
    risk = earnings_conf.get("earnings_risk_label") or "UNKNOWN_EARNINGS_RISK"
    if status == "CLEAN_RUNWAY":
        return 85.0, ["clean earnings runway"]
    if status == "EARNINGS_TOO_CLOSE":
        return 25.0, ["earnings_too_close"]
    if status == "EARNINGS_BEFORE_EXPIRATION":
        return 35.0, ["earnings before expiration"]
    if risk == "HIGH_EARNINGS_RISK":
        return 30.0, ["high earnings/catalyst timing risk"]
    return 50.0, [status.lower()]


def score_news_impact(news_items: List[Dict[str, Any]]) -> Tuple[float, List[str]]:
    if not news_items:
        return 45.0, ["no cached news impact"]
    avg = sum(float(n.get("impact_score") or 0) for n in news_items) / len(news_items)
    conflicts = sum(1 for n in news_items if n.get("thesis_effect") == "contradicts")
    score = avg
    if conflicts:
        score -= conflicts * 8
    return _clamp(score), []


def apply_penalties(
    base_score: float,
    penalty_keys: List[str],
    *,
    cfg: Optional[Dict[str, Any]] = None,
) -> float:
    cfg = cfg or load_confluence_config()
    pen = cfg.get("penalties") or {}
    total = base_score
    for key in penalty_keys:
        total -= float(pen.get(key) or 5)
    return _clamp(total)


def weighted_confluence_score(components: Dict[str, float], *, cfg: Optional[Dict[str, Any]] = None) -> float:
    cfg = cfg or load_confluence_config()
    w = cfg.get("weights") or {}
    total_w = sum(float(w.get(k) or 0) for k in components)
    if total_w <= 0:
        return 0.0
    score = sum(components[k] * float(w.get(k) or 0) for k in components) / total_w
    return _clamp(score)


def confluence_label(score: float, *, blockers: List[str], missing: List[str], cfg: Optional[Dict[str, Any]] = None) -> ConfluenceLabel:
    if "evidence_gate_block" in blockers or "no_valid_risk_plan" in blockers:
        return "BLOCKED_CONFLUENCE"
    if len(missing) >= 4 or score < 15:
        return "INSUFFICIENT_DATA"
    cfg = cfg or load_confluence_config()
    labels = cfg.get("labels") or {}
    if score >= float(labels.get("high_min") or 75):
        return "HIGH_CONFLUENCE_RESEARCH"
    if score >= float(labels.get("moderate_min") or 55):
        return "MODERATE_CONFLUENCE_RESEARCH"
    if score >= float(labels.get("low_min") or 35):
        return "LOW_CONFLUENCE_WATCHLIST"
    return "BLOCKED_CONFLUENCE"
