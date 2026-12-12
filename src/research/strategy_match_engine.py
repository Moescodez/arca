"""
FULL TERMINAL — Strategy Match Engine.

Scores how well a ticker matches configs/user_strategy.yaml using verified scan/backtest data.
Research-only — no trade instructions.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.research.ticker_data import load_user_strategy

MatchConfidence = str  # STRONG_MATCH | MODERATE_MATCH | WEAK_MATCH | NO_MATCH


def _grade_confidence(score: float, cfg: Dict[str, Any]) -> MatchConfidence:
    sc = cfg.get("scoring") or {}
    if score >= float(sc.get("strong_match_min") or 75):
        return "STRONG_MATCH"
    if score >= float(sc.get("moderate_match_min") or 55):
        return "MODERATE_MATCH"
    if score >= float(sc.get("weak_match_min") or 35):
        return "WEAK_MATCH"
    return "NO_MATCH"


def evaluate_strategy_match(record: Dict[str, Any], *, strategy: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Return strategy match payload for one ticker record."""
    cfg = strategy or load_user_strategy()
    sym = str(record.get("ticker") or "").upper()
    matched: List[str] = []
    failed: List[str] = []
    score = 50.0

    data_status = str(record.get("data_status") or "OK")
    min_data = str((cfg.get("data_quality") or {}).get("minimum_data_status") or "OK")
    if data_status != min_data:
        failed.append(f"data_status_{data_status}")
        score -= 25
    else:
        matched.append("data_status_ok")

    bt = (record.get("analyst_reports") or {}).get("backtest") or {}
    bt_label = str(bt.get("backtest_edge_label") or record.get("historical_dependability_label") or "INSUFFICIENT")
    sample = int(bt.get("sample_size") or record.get("historical_sample_size") or 0)
    min_sample = int((cfg.get("data_quality") or {}).get("minimum_backtest_sample_size") or 8)
    warn_sample = int((cfg.get("data_quality") or {}).get("warn_if_sample_below") or 15)

    if bt_label in ("INSUFFICIENT", "AVOID"):
        failed.append(f"backtest_{bt_label}")
        score -= 20
    elif bt_label in ("DEVELOPING", "DEPENDABLE"):
        matched.append(f"backtest_{bt_label}")
        score += 10

    sample_warning = None
    if sample < min_sample:
        failed.append("backtest_sample_too_small")
        score -= 15
        sample_warning = f"sample size {sample} below minimum {min_sample}"
    elif sample < warn_sample:
        sample_warning = f"sample size {sample} below preferred {warn_sample}"

    tech = (record.get("analyst_reports") or {}).get("technical") or {}
    bias = str(tech.get("technical_bias") or record.get("trade_bias") or "watch").lower()
    trend = str(record.get("trend") or tech.get("trend") or "").lower()
    if (cfg.get("trend_filters") or {}).get("require_daily_not_bearish"):
        if trend in ("bearish", "strong_bearish"):
            failed.append("daily_trend_bearish")
            score -= 15
        elif trend in ("bullish", "strong_bullish"):
            matched.append("daily_trend_bullish")
            score += 10

    rp = record.get("risk_plan") or {}
    rr = rp.get("estimated_rr") or rp.get("risk_reward_ratio")
    min_rr = float((cfg.get("risk") or {}).get("minimum_rr") or 1.5)
    if rr is not None:
        try:
            rr_f = float(rr)
            if rr_f >= min_rr:
                matched.append(f"rr_{rr_f}_meets_min")
                score += 12
            else:
                failed.append("rr_below_threshold")
                score -= 12
        except (TypeError, ValueError):
            failed.append("rr_missing")
    else:
        failed.append("rr_missing")
        score -= 8

    inv_dist = rp.get("invalidation_distance_pct")
    max_inv = float((cfg.get("risk") or {}).get("max_invalidation_distance_pct") or 12.0)
    if inv_dist is not None:
        try:
            if float(inv_dist) <= max_inv:
                matched.append("invalidation_distance_ok")
                score += 8
            else:
                failed.append("invalidation_too_wide")
                score -= 10
        except (TypeError, ValueError):
            pass

    setup = str(record.get("setup_label") or tech.get("technical_grade") or "C")
    if setup in ("A", "A+", "B"):
        matched.append(f"setup_grade_{setup}")
        score += 8
    else:
        failed.append(f"setup_grade_{setup}")

    patterns = record.get("pattern_matches") or record.get("detected_patterns") or []
    preferred = (cfg.get("pattern_preference") or [])
    if patterns and preferred:
        names = [str(p.get("pattern") or p.get("pattern_name") or p).lower() for p in patterns]
        if any(any(pref in n for pref in preferred) for n in names):
            matched.append("preferred_pattern_present")
            score += 10

    score = max(0.0, min(100.0, round(score, 1)))
    confidence = _grade_confidence(score, cfg)

    win_rate = bt.get("historical_win_rate") or record.get("historical_win_rate")
    false_bo = bt.get("false_breakout_rate") or record.get("historical_false_breakout_rate")

    return {
        "ticker": sym,
        "strategy_match_score": score,
        "strategy_confidence": confidence,
        "setup_type": record.get("setup_label") or setup,
        "matched_rules": matched,
        "failed_rules": failed,
        "historical_sample_size": sample,
        "historical_success_rate": win_rate,
        "average_favorable_move": record.get("historical_avg_forward_return"),
        "false_breakout_rate": false_bo,
        "best_timeframe": record.get("preferred_timeframe") or "1D",
        "sample_size_warning": sample_warning,
        "research_only": True,
        "note": "Strategy match for research prioritization — manual review required",
    }


def rank_strategy_matches(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = [evaluate_strategy_match(r) for r in records if r.get("ticker")]
    rows.sort(key=lambda x: (-x.get("strategy_match_score", 0), x.get("ticker", "")))
    return rows
