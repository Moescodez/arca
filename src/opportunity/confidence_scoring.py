"""
Phase F — Research confidence layer (context only; does not override classifications).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _label_from_score(score: float) -> str:
    if score >= 75:
        return "High Confidence"
    if score >= 50:
        return "Medium Confidence"
    if score >= 25:
        return "Low Confidence"
    return "Insufficient Data"


def _desk_confidence(
    record: Dict[str, Any],
    desk_key: str,
    *,
    score_field: str,
    missing_fields: List[str],
) -> Tuple[float, str]:
    reports = record.get("analyst_reports") or {}
    desk = reports.get(desk_key) or {}
    base = 55.0
    conf = desk.get(f"{desk_key}_confidence") or desk.get("confidence")
    if isinstance(conf, str):
        conf_map = {"high": 80, "medium": 60, "low": 35}
        base = float(conf_map.get(conf.lower(), 55))
    score = record.get(score_field)
    if score is not None:
        try:
            base = (base + float(score)) / 2.0
        except (TypeError, ValueError):
            pass
    missing = desk.get(f"missing_{desk_key}_inputs") or desk.get("missing_catalyst_inputs") or []
    for field in missing_fields:
        if not record.get(field):
            base -= 8.0
    for m in missing:
        base -= 5.0
    integrations = record.get("data_integrations") or {}
    if integrations.get("sentiment") in ("missing", "skipped") and desk_key == "catalyst_quartr":
        base -= 10.0
    if record.get("data_status") == "BAD_DATA":
        base -= 20.0
    elif record.get("data_status") == "WARNING":
        base -= 8.0
    return max(0.0, min(base, 100.0)), _label_from_score(max(0.0, min(base, 100.0)))


def _backtest_confidence(record: Dict[str, Any]) -> Tuple[float, str]:
    score = 50.0
    label = record.get("historical_dependability_label") or record.get("dependability_label")
    if label == "DEPENDABLE":
        score = 80.0
    elif label == "DEVELOPING":
        score = 65.0
    elif label == "PROMISING":
        score = 55.0
    elif label in ("WEAK", "AVOID"):
        score = 25.0
    elif label == "INSUFFICIENT":
        score = 30.0
    sample = record.get("historical_sample_size") or record.get("backtest_sample_size")
    if sample is not None:
        try:
            n = int(sample)
            if n < 5:
                score -= 15.0
            elif n < 15:
                score -= 5.0
        except (TypeError, ValueError):
            pass
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 45:
        score -= 10.0
    if record.get("backtest_context_stale"):
        score -= 12.0
    score = max(0.0, min(score, 100.0))
    return score, _label_from_score(score)


def _research_board_confidence(record: Dict[str, Any], desk_scores: Dict[str, float]) -> Tuple[float, str]:
    if not desk_scores:
        return 0.0, "Insufficient Data"
    avg = sum(desk_scores.values()) / len(desk_scores)
    tier = record.get("opportunity_tier") or ""
    if tier == "Avoid / Weak Setups":
        avg = min(avg, 40.0)
    return round(avg, 1), _label_from_score(avg)


def enrich_confidence_scoring(record: Dict[str, Any]) -> Dict[str, Any]:
    """Add desk confidence scores — context only, no classification override."""
    fund_s, fund_l = _desk_confidence(
        record, "fundamentals", score_field="company_evaluation_score", missing_fields=[]
    )
    tech_s, tech_l = _desk_confidence(
        record, "technical", score_field="technical_composite_score", missing_fields=[]
    )
    cat_s, cat_l = _desk_confidence(
        record,
        "catalyst_quartr",
        score_field="catalyst_composite_score",
        missing_fields=["last_earnings_date"],
    )
    bt_s, bt_l = _backtest_confidence(record)
    opts_s, opts_l = _desk_confidence(record, "options", score_field="options_opportunity_score", missing_fields=[])
    risk_s, risk_l = _desk_confidence(record, "risk", score_field="trade_ready_score", missing_fields=[])

    rb_s, rb_l = _research_board_confidence(
        record,
        {"fund": fund_s, "tech": tech_s, "cat": cat_s, "bt": bt_s, "opts": opts_s, "risk": risk_s},
    )

    return {
        "fundamentals_confidence_score": round(fund_s, 1),
        "fundamentals_confidence_label": fund_l,
        "technical_confidence_score": round(tech_s, 1),
        "technical_confidence_label": tech_l,
        "catalyst_confidence_score": round(cat_s, 1),
        "catalyst_confidence_label": cat_l,
        "backtest_confidence_score": round(bt_s, 1),
        "backtest_confidence_label": bt_l,
        "options_confidence_score": round(opts_s, 1),
        "options_confidence_label": opts_l,
        "risk_confidence_score": round(risk_s, 1),
        "risk_confidence_label": risk_l,
        "research_board_confidence_score": rb_s,
        "research_board_confidence_label": rb_l,
    }
