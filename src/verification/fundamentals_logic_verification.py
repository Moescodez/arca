"""VERIFY1A — Fundamentals logic audit."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from configs.fundamentals_blueprint import (
    BLUEPRINT_WEIGHT_TOTAL,
    FUNDAMENTALS_CATEGORY_KEYS,
    FUNDAMENTALS_CATEGORY_WEIGHTS,
)
from src.strategy.fundamentals_analyst import (
    compute_blueprint_total,
    resolve_foundation_label,
)
from src.verification.common import (
    aggregate_verdict,
    resolve_records,
    write_verification_artifacts,
)

REQUIRED_DESK_FIELDS = (
    "fundamentals_score",
    "fundamentals_grade",
    "company_label",
    "category_scores",
    "fundamentals_evidence",
    "top_fundamental_strengths",
    "top_fundamental_risks",
    "missing_fundamental_inputs",
    "fundamentals_confidence",
    "confidence_explanation",
    "fundamentals_summary",
)

PLACEHOLDER_MARKERS = (
    "placeholder",
    "not scored from transcript",
    "blueprint score on record (fundamentals snapshot not attached)",
)


def _is_placeholder_only(desk: Dict[str, Any], evidence: List[Dict[str, Any]]) -> bool:
    if not evidence:
        return True
    scored = sum(1 for row in evidence if row.get("score") is not None and not row.get("missing_data"))
    if scored == 0:
        return True
    summary = str(desk.get("fundamentals_summary") or "").lower()
    return any(m in summary for m in PLACEHOLDER_MARKERS) and scored < 4


def verify_fundamentals_record(record: Dict[str, Any]) -> Dict[str, Any]:
    from src.opportunity.analyst_reports import build_analyst_reports

    rec = dict(record)
    reports = build_analyst_reports(rec)
    desk = reports.get("fundamentals") or {}
    blueprint = rec.get("fundamentals_blueprint") or {}
    category_scores = desk.get("category_scores") or blueprint.get("category_scores") or {}
    evidence = desk.get("fundamentals_evidence") or blueprint.get("fundamentals_evidence") or []
    missing = desk.get("missing_data") or blueprint.get("missing_data") or []

    weights = {str(c["key"]): int(c["weight"]) for c in FUNDAMENTALS_CATEGORY_WEIGHTS}
    weight_total = sum(weights.values())

    recomputed_total, coverage = compute_blueprint_total(category_scores)
    expected_foundation, expected_letter = resolve_foundation_label(recomputed_total)
    on_label = desk.get("foundation_label") or desk.get("company_label") or ""
    on_score = desk.get("fundamentals_score")

    grade_ok = True
    if recomputed_total is not None and on_score is not None:
        grade_ok = abs(float(recomputed_total) - float(on_score)) < 1.5
    if on_label and expected_foundation and on_label not in (expected_foundation, "Missing Data", "ETF / Foundation N/A"):
        if on_label != expected_foundation:
            grade_ok = False

    checks = {
        "categories_present": len(FUNDAMENTALS_CATEGORY_KEYS) == 13,
        "weights_total_100": weight_total == 100 == BLUEPRINT_WEIGHT_TOTAL,
        "evidence_rows_complete": len(evidence) == 13,
        "required_fields_present": bool(desk.get("fundamentals_summary") and (evidence or desk.get("company_label"))),
        "grade_derivation_ok": grade_ok,
        "not_placeholder_only": not _is_placeholder_only(desk, evidence),
        "missing_data_explicit": bool(missing) or any(r.get("missing_data") for r in evidence),
    }
    if desk.get("company_label") in ("Missing Data", "ETF / Foundation N/A"):
        checks["not_placeholder_only"] = True
        if missing or any(r.get("missing_data") for r in evidence):
            checks["required_fields_present"] = True

    from src.data.fetch_gap_planner import build_fetch_gap_plan
    from src.data.source_agreement import agreement_from_record

    agreement = agreement_from_record(rec)
    fetch_actions = [p.get("command_or_manual_action") for p in build_fetch_gap_plan(rec)[:6]]

    warnings: List[str] = []
    if missing:
        warnings.append(f"{len(missing)} categories missing data: {', '.join(missing[:5])}")
    if coverage < 0.75:
        warnings.append(f"coverage ratio {coverage:.0%} below 75%")
    if agreement.get("critical_single_source_fields"):
        warnings.append(f"single-source fields: {', '.join(agreement['critical_single_source_fields'][:4])}")
    for row in evidence:
        if row.get("missing_data"):
            continue
        if row.get("score") is not None and float(row["score"]) < 40:
            warnings.append(f"low category score: {row.get('category')}")

    verdict = aggregate_verdict(checks, warnings=warnings)
    if verdict == "FAIL" and checks.get("missing_data_explicit") and checks.get("evidence_rows_complete"):
        verdict = "WARNING"

    category_rows = []
    for key in FUNDAMENTALS_CATEGORY_KEYS:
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

    snap = rec.get("fundamentals_snapshot") or {}
    source_fields = {
        "fundamentals_snapshot": bool(snap.get("available")),
        "company_fundamentals_source": rec.get("company_fundamentals_source"),
        "data_sources_fundamentals": (rec.get("data_sources") or {}).get("fundamentals"),
        "fundamentals_sources": snap.get("fundamentals_sources"),
    }

    return {
        "ticker": rec.get("ticker"),
        "verdict": verdict,
        "checks": checks,
        "warnings": warnings,
        "categories_found": list(FUNDAMENTALS_CATEGORY_KEYS),
        "weights_found": weights,
        "weight_total": weight_total,
        "category_scores": category_scores,
        "category_evidence": category_rows,
        "missing_categories": missing,
        "final_label_calculation": {
            "recomputed_total": recomputed_total,
            "coverage_ratio": coverage,
            "expected_foundation_label": expected_foundation,
            "expected_letter_grade": expected_letter,
            "on_record_label": on_label,
            "on_record_score": on_score,
        },
        "source_fields_used": source_fields,
        "desk_output": {k: desk.get(k) for k in REQUIRED_DESK_FIELDS},
        "source_agreement_status": agreement.get("source_agreement_status"),
        "critical_single_source_fields": agreement.get("critical_single_source_fields"),
        "missing_source_fields": agreement.get("missing_fields"),
        "recommended_fetch_actions": fetch_actions,
        "fundamentals_source_confidence": agreement.get("source_confidence_score"),
        "fundamentals_source_warnings": agreement.get("source_agreement_explanation"),
        "logic_modules": [
            "configs/fundamentals_blueprint.py",
            "src/strategy/fundamentals_analyst.py",
            "src/strategy/fundamentals_evidence.py",
            "src/strategy/company_evaluation.py",
        ],
    }


def run_fundamentals_logic_verification(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
) -> Dict[str, Any]:
    records, source = resolve_records(ticker=ticker, latest=latest)
    if not records:
        hint = f"No data for {ticker}" if ticker else "No research_board_full JSON found"
        return {
            "title": "Fundamentals Logic Verification",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "verdict": "FAIL",
            "summary": hint,
            "source_path": source,
            "tickers": [],
        }

    tickers_out = [verify_fundamentals_record(r) for r in records]
    verdicts = [t["verdict"] for t in tickers_out]
    if all(v == "PASS" for v in verdicts):
        overall = "PASS"
    elif any(v == "FAIL" for v in verdicts):
        overall = "FAIL"
    else:
        overall = "WARNING"

    payload = {
        "title": "Fundamentals Logic Verification (VERIFY1A)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "verdict": overall,
        "source_path": source,
        "summary": f"Verified {len(tickers_out)} ticker(s). PASS={verdicts.count('PASS')} WARNING={verdicts.count('WARNING')} FAIL={verdicts.count('FAIL')}",
        "tickers": tickers_out,
        "checks": {
            "all_categories_13": all(t["checks"]["categories_present"] for t in tickers_out),
            "weights_total_100": all(t["checks"]["weights_total_100"] for t in tickers_out),
        },
    }
    md, js = write_verification_artifacts("fundamentals_logic_verification", payload)
    payload["report_paths"] = {"markdown": md, "json": js}
    return payload


def format_fundamentals_verification_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "FUNDAMENTALS LOGIC VERIFICATION (VERIFY1A)",
        "=" * 50,
        f"Verdict: {payload.get('verdict')}",
        f"Source: {payload.get('source_path')}",
        payload.get("summary", ""),
    ]
    for item in payload.get("tickers") or []:
        lines.append(f"\n  {item.get('ticker')} — {item.get('verdict')}")
        for k, ok in (item.get("checks") or {}).items():
            lines.append(f"    · {k}: {'OK' if ok else 'FAIL'}")
        calc = item.get("final_label_calculation") or {}
        lines.append(
            f"    · label {calc.get('on_record_label')} score {calc.get('on_record_score')} "
            f"(expected {calc.get('expected_foundation_label')} / {calc.get('recomputed_total')})"
        )
        missing = item.get("missing_categories") or []
        if missing:
            lines.append(f"    · missing: {', '.join(missing[:6])}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
