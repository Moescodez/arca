"""VERIFY1B — Technical logic audit."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from configs.technical_blueprint import (
    BLUEPRINT_WEIGHT_TOTAL,
    TECHNICAL_CATEGORY_KEYS,
    TECHNICAL_CATEGORY_WEIGHTS,
)
from src.verification.common import aggregate_verdict, resolve_records, write_verification_artifacts

REQUIRED_DESK_FIELDS = (
    "technical_score",
    "technical_grade",
    "technical_bias",
    "category_scores",
    "technical_evidence",
    "top_technical_strengths",
    "top_technical_risks",
    "missing_technical_inputs",
    "technical_confidence",
    "technical_confidence_explanation",
    "technical_summary",
)

PLACEHOLDER_MARKERS = ("placeholder", "not on record", "missing ohlcv")


def verify_technical_record(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.opportunity.analyst_reports import build_analyst_reports

    rec = dict(record)
    reports = build_analyst_reports(rec)
    desk = reports.get("technical") or {}
    blueprint = rec.get("technical_blueprint") or {}
    category_scores = desk.get("category_scores") or blueprint.get("category_scores") or {}
    evidence = desk.get("technical_evidence") or blueprint.get("technical_evidence") or []
    missing = desk.get("missing_technical_inputs") or blueprint.get("missing_data") or []

    weights = {str(c["key"]): int(c["weight"]) for c in TECHNICAL_CATEGORY_WEIGHTS}
    rules_grade = rec.get("setup_label")
    blueprint_grade = desk.get("technical_grade")
    risks = desk.get("top_technical_risks") or desk.get("technical_risks") or []
    risk_text = " ".join(str(r) for r in risks).lower()

    checks = {
        "categories_present": len(TECHNICAL_CATEGORY_KEYS) == 13,
        "weights_total_100": sum(weights.values()) == 100 == BLUEPRINT_WEIGHT_TOTAL,
        "evidence_rows_complete": len(evidence) == 13,
        "required_fields_present": bool(desk.get("technical_grade") and desk.get("technical_summary")),
        "rules_grade_on_record": bool(rules_grade),
        "not_placeholder_only": not (
            rec.get("data_status") == "BAD_DATA" and not evidence
        ),
    }
    if desk.get("technical_grade") and str(desk.get("technical_summary", "")).lower():
        if any(m in str(desk.get("technical_summary", "")).lower() for m in PLACEHOLDER_MARKERS):
            checks["not_placeholder_only"] = len([e for e in evidence if e.get("score") is not None]) >= 5

    warnings: List[str] = []
    if "volume" in risk_text and ("weak" in risk_text or "not confirmed" in risk_text):
        warnings.append("weak volume flagged in technical risks")
    if "r/r" in risk_text or "risk/reward" in risk_text:
        warnings.append("R/R weakness flagged in technical risks")
    if "backtest avoid" in risk_text or "avoid" in risk_text:
        warnings.append("backtest AVOID appears in technical risks")
    if missing:
        warnings.append(f"{len(missing)} technical inputs missing")

    verdict = aggregate_verdict(checks, warnings=warnings)
    if verdict == "FAIL" and checks.get("evidence_rows_complete") and desk.get("technical_summary"):
        verdict = "WARNING"

    from src.data.fetch_gap_planner import build_fetch_gap_plan
    from src.data.source_agreement import agreement_from_record

    agreement = agreement_from_record(rec)
    fetch_actions = [p.get("command_or_manual_action") for p in build_fetch_gap_plan(rec)[:6]]

    category_rows = []
    for key in TECHNICAL_CATEGORY_KEYS:
        ev = next((r for r in evidence if r.get("category_key") == key), {})
        category_rows.append(
            {
                "category": ev.get("category") or key,
                "weight": weights.get(key, 0),
                "score": ev.get("score"),
                "evidence": ev.get("evidence"),
                "missing_data": ev.get("missing_data", key in missing),
                "warning": ev.get("warning"),
            }
        )

    rp = rec.get("risk_plan") or {}
    return {
        "ticker": rec.get("ticker"),
        "verdict": verdict,
        "checks": checks,
        "warnings": warnings,
        "rules_grade": rules_grade,
        "blueprint_grade": blueprint_grade,
        "blueprint_score": desk.get("technical_score"),
        "technical_bias": desk.get("technical_bias") or rec.get("trade_bias"),
        "category_scores": category_scores,
        "category_evidence": category_rows,
        "patterns_detected": rec.get("patterns") or [],
        "risk_reward": rp.get("risk_reward_ratio") or rec.get("risk_reward_ratio"),
        "volume_confirmation": category_scores.get("volume_confirmation"),
        "support_resistance": category_scores.get("support_resistance"),
        "invalidation": rp.get("invalidation_level"),
        "false_breakout_risk": rec.get("historical_false_breakout_rate"),
        "backtest_label": (reports.get("backtest") or {}).get("backtest_edge_label"),
        "data_quality": rec.get("data_status"),
        "desk_output": {k: desk.get(k) for k in REQUIRED_DESK_FIELDS},
        "source_agreement_status": agreement.get("source_agreement_status"),
        "ohlcv_source_status": rec.get("ohlcv_source") or rec.get("data_status"),
        "recommended_fetch_actions": fetch_actions,
        "support_resistance_evidence": {
            "support": (rec.get("key_levels") or {}).get("support"),
            "resistance": (rec.get("key_levels") or {}).get("resistance"),
        },
        "invalidation_evidence": rp.get("invalidation_level"),
        "target_evidence": rp.get("target_price"),
        "false_breakout_risk": rec.get("historical_false_breakout_rate"),
        "logic_modules": [
            "configs/technical_blueprint.py",
            "src/strategy/technical_analyst.py",
            "src/strategy/technical_evidence.py",
            "src/scoring/rules_grader.py",
        ],
    }


def run_technical_logic_verification(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
) -> Dict[str, Any]:
    records, source = resolve_records(ticker=ticker, latest=latest)
    if not records:
        return {
            "title": "Technical Logic Verification",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "verdict": "FAIL",
            "summary": "No research data found",
            "source_path": source,
            "tickers": [],
        }

    tickers_out = [verify_technical_record(r) for r in records]
    verdicts = [t["verdict"] for t in tickers_out]
    if all(v == "PASS" for v in verdicts):
        overall = "PASS"
    elif any(v == "FAIL" for v in verdicts):
        overall = "FAIL"
    else:
        overall = "WARNING"

    payload = {
        "title": "Technical Logic Verification (VERIFY1B)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "verdict": overall,
        "source_path": source,
        "summary": f"Verified {len(tickers_out)} ticker(s).",
        "tickers": tickers_out,
    }
    md, js = write_verification_artifacts("technical_logic_verification", payload)
    payload["report_paths"] = {"markdown": md, "json": js}
    return payload


def format_technical_verification_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "TECHNICAL LOGIC VERIFICATION (VERIFY1B)",
        "=" * 50,
        f"Verdict: {payload.get('verdict')}",
        f"Source: {payload.get('source_path')}",
    ]
    for item in payload.get("tickers") or []:
        lines.append(f"\n  {item.get('ticker')} — {item.get('verdict')}")
        lines.append(
            f"    · rules {item.get('rules_grade')} | blueprint {item.get('blueprint_grade')} "
            f"| R/R {item.get('risk_reward')} | backtest {item.get('backtest_label')}"
        )
        pats = item.get("patterns_detected") or []
        if pats:
            lines.append(f"    · patterns: {', '.join(str(p) for p in pats[:4])}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
