"""Phase 12C — transparent research confidence score (0–100, capped)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

MIN_SAMPLE_HIGH = 15
MIN_SAMPLE_MEDIUM = 5

HIGH_LABEL = "High Confidence Research Setup"
MEDIUM_LABEL = "Medium Confidence Research Setup"
LOW_LABEL = "Low Confidence / Study Only"
INSUFFICIENT_LABEL = "Insufficient Evidence"


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, round(v, 1)))


def _freshness_penalty(freshness: Optional[Dict[str, Any]]) -> tuple[float, List[str]]:
    if not freshness:
        return 15.0, ["freshness unknown"]
    summary = str(freshness.get("summary_status") or freshness.get("overall") or "").upper()
    stale_count = int(freshness.get("stale_count") or 0)
    missing_count = int(freshness.get("missing_count") or 0)
    reasons: List[str] = []
    penalty = 0.0
    if summary in ("MISSING", "UNKNOWN") or missing_count >= 4:
        penalty += 35.0
        reasons.append("missing desk artifacts")
    elif summary == "STALE" or stale_count >= 2:
        penalty += 20.0
        reasons.append("stale artifacts")
    elif stale_count or missing_count:
        penalty += 10.0
        reasons.append("partial freshness gaps")
    return penalty, reasons


def compute_confidence_score(
    record: Optional[Dict[str, Any]],
    *,
    confluence: Optional[Dict[str, Any]] = None,
    risk_plan: Optional[Dict[str, Any]] = None,
    backtest: Optional[Dict[str, Any]] = None,
    pattern_qa: Optional[Dict[str, Any]] = None,
    freshness: Optional[Dict[str, Any]] = None,
    journal_stats: Optional[Dict[str, Any]] = None,
    options_research: Optional[Dict[str, Any]] = None,
    evidence_completeness: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Transparent confidence — never inflates with weak sample or missing data."""
    reasons: List[str] = []
    missing: List[str] = []
    caps: List[str] = []
    score = 50.0

    completeness = evidence_completeness or {}
    comp_score = float(completeness.get("evidence_completeness_score") or 0)
    if comp_score:
        score = comp_score * 0.35
        reasons.append(f"evidence completeness {comp_score:.0f}")
    elif record:
        score = 40.0
        missing.append("evidence_completeness")

    conf = confluence or {}
    conf_score = float(conf.get("confluence_score") or 0)
    if conf_score:
        score += conf_score * 0.35
        reasons.append(f"confluence {conf_score:.0f}")
    else:
        missing.append("confluence.json")
        score -= 10.0

    rp = risk_plan or (record or {}).get("risk_plan") or {}
    if rp.get("target_price") and rp.get("invalidation_price"):
        score += 12.0
        reasons.append("valid risk plan")
    else:
        missing.append("risk_plan target/invalidation")
        caps.append("risk_plan_missing")
        score -= 15.0

    bt = backtest or {}
    sample = int(bt.get("sample_size") or bt.get("historical_sample_size") or 0)
    if sample >= MIN_SAMPLE_HIGH:
        wr = bt.get("historical_win_rate") or bt.get("win_rate")
        if wr is not None:
            score += float(wr) * 20.0
            reasons.append(f"backtest sample {sample} · win rate {float(wr):.0%} observed tendency")
        else:
            score += 8.0
            reasons.append(f"backtest sample {sample}")
    elif sample >= MIN_SAMPLE_MEDIUM:
        score += 4.0
        caps.append("low_sample")
        reasons.append(f"backtest sample {sample} — requires validation")
    else:
        caps.append("insufficient_sample")
        missing.append("backtest sample >= 5")
        score -= 8.0

    qa = pattern_qa or {}
    if qa.get("result") == "FAIL":
        caps.append("pattern_qa_fail")
        score -= 20.0
        reasons.append("pattern QA failed")
    elif qa.get("result") == "PASS":
        score += 5.0

    fresh_pen, fresh_reasons = _freshness_penalty(freshness)
    score -= fresh_pen
    reasons.extend(fresh_reasons)

    if str((record or {}).get("data_status") or "") in ("BAD_DATA", "MISSING_DATA"):
        caps.append("bad_data")
        score -= 25.0
        missing.append("data_status OK")

    js = journal_stats or {}
    obs_rate = js.get("observed_outcome_rate")
    js_n = int(js.get("validation_sample") or 0)
    if js_n >= 3 and obs_rate is not None:
        score += float(obs_rate) * 10.0
        reasons.append(f"journal observed outcome rate {float(obs_rate):.0%} (n={js_n})")
    elif js_n == 0:
        missing.append("journal validation sample")

    opt = options_research or {}
    if opt:
        liq = str(opt.get("liquidity_label") or opt.get("strategy_label") or "")
        if "AVOID" in liq or "INSUFFICIENT" in liq:
            score -= 8.0
            reasons.append("thin options liquidity")
        elif liq:
            score += 3.0

    score = _clamp(score)

    max_score = 100.0
    sample_warning = None
    if "insufficient_sample" in caps:
        max_score = min(max_score, 45.0)
        sample_warning = "Insufficient backtest sample — confidence capped"
    elif "low_sample" in caps:
        max_score = min(max_score, 65.0)
        sample_warning = "Low backtest sample — requires validation"
    if "bad_data" in caps or fresh_pen >= 25:
        max_score = min(max_score, 50.0)
    if "pattern_qa_fail" in caps:
        max_score = min(max_score, 40.0)
    if "risk_plan_missing" in caps:
        max_score = min(max_score, 35.0)

    score = min(score, max_score)
    score = _clamp(score)

    if score >= 75 and max_score >= 75 and "insufficient_sample" not in caps:
        label = HIGH_LABEL
    elif score >= 55 and max_score >= 55:
        label = MEDIUM_LABEL
    elif score >= 35:
        label = LOW_LABEL
    else:
        label = INSUFFICIENT_LABEL

    return {
        "confidence_score": score,
        "confidence_label": label,
        "reason_bullets": reasons[:8],
        "missing_evidence": missing[:8],
        "sample_size_warning": sample_warning,
        "caps_applied": caps,
        "backtest_sample_size": sample,
        "research_only": True,
    }
