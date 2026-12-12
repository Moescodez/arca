"""DATAEDGE1 — Evidence completeness gate before High Conviction / Top 5."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.data.data_coverage_audit import audit_ticker_coverage
from src.data.fetch_gap_planner import build_fetch_gap_plan
from src.data.source_agreement import agreement_from_record

PLACEHOLDER_MARKERS = (
    "no accuracy report attached",
    "placeholder",
    "not scored from transcript",
    "blueprint score on record (fundamentals snapshot not attached)",
)

DESK_NAMES = ("fundamentals", "technical", "catalyst_quartr", "backtest", "options", "risk")


def _desk(record: Dict[str, Any], name: str) -> Dict[str, Any]:
    return (record.get("analyst_reports") or {}).get(name) or {}


def _has_placeholder(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in PLACEHOLDER_MARKERS)


def _fundamentals_evidence_ok(record: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    """Return (ok, issues, severity) where severity is pass/warning/fail."""
    fund = _desk(record, "fundamentals")
    label = fund.get("foundation_label") or fund.get("company_label") or ""
    evidence = fund.get("fundamentals_evidence") or []
    missing = fund.get("missing_fundamental_inputs") or fund.get("missing_data") or []

    if not fund or (not fund.get("fundamentals_summary") and not evidence):
        return False, ["fundamentals desk missing"], "fail"
    if label == "ETF / Foundation N/A":
        return True, [], "pass"
    if len(evidence) < 13:
        return False, ["fundamentals evidence table incomplete"], "fail"
    scored = sum(1 for r in evidence if r.get("score") is not None and not r.get("missing_data"))
    explicit_missing = sum(1 for r in evidence if r.get("missing_data"))
    if scored == 0 and not explicit_missing:
        return False, ["fundamentals placeholder-only"], "fail"
    if label in ("Missing Data",) and scored < 4:
        return False, ["fundamentals missing data without coverage"], "warning"
    if missing or explicit_missing >= 5:
        return True, [f"{len(missing) or explicit_missing} fundamentals categories missing — explicit in evidence"], "warning"
    if _has_placeholder(str(fund.get("fundamentals_summary") or "")) and scored < 8:
        return False, ["fundamentals summary placeholder-only"], "fail"
    return True, [], "pass"


def _technical_evidence_ok(record: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    tech = _desk(record, "technical")
    if not tech:
        return False, ["technical desk missing"], "fail"
    if record.get("data_status") == "BAD_DATA":
        evidence = tech.get("technical_evidence") or []
        if evidence and any(not r.get("missing_data") for r in evidence):
            return True, ["BAD_DATA flagged — evidence shows gaps"], "warning"
        return False, ["technical data BAD_DATA"], "fail"
    evidence = tech.get("technical_evidence") or []
    if len(evidence) < 13:
        return False, ["technical evidence table incomplete"], "fail"
    if not tech.get("technical_grade") or not tech.get("technical_summary"):
        return False, ["technical desk missing grade or summary"], "fail"
    risks = " ".join(str(r) for r in (tech.get("top_technical_risks") or [])).lower()
    issues = []
    if "r/r" in risks or "risk/reward" in risks:
        issues.append("bad R/R explicitly flagged in technical risks")
    if "volume" in risks and "weak" in risks:
        issues.append("weak volume flagged in technical risks")
    if issues:
        return True, issues, "warning"
    return True, [], "pass"


def _pattern_evidence_ok(record: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    patterns = record.get("patterns") or record.get("matched_patterns") or []
    if not patterns:
        return True, ["no pattern detected — not required"], "pass"
    if not record.get("backtest_context_available") and not record.get("matched_pattern_stats"):
        return True, ["pattern detected, historical evidence missing"], "warning"
    edge = record.get("historical_dependability_label") or _desk(record, "backtest").get("backtest_edge_label")
    if edge == "AVOID":
        return True, ["backtest AVOID — do not strengthen conviction"], "warning"
    if edge == "INSUFFICIENT":
        return True, ["backtest INSUFFICIENT sample"], "warning"
    return True, [], "pass"


def _backtest_evidence_ok(record: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    bt = _desk(record, "backtest")
    label = bt.get("backtest_edge_label") or record.get("historical_dependability_label")
    summary = str(bt.get("backtest_summary") or "")
    if not bt:
        return False, ["backtest desk missing"], "fail"
    if _has_placeholder(summary) and not label:
        return False, ["backtest desk placeholder only"], "fail"
    if label in (None, ""):
        return True, ["backtest label missing — partial"], "warning"
    return True, [], "pass"


def _source_confidence_ok(record: Dict[str, Any]) -> Tuple[bool, List[str], str]:
    agreement = agreement_from_record(record)
    status = str(agreement.get("source_agreement_status") or record.get("source_agreement_status") or "")
    if status == "Conflict":
        return False, ["source agreement Conflict"], "fail"
    if status == "Missing":
        return False, ["source agreement Missing"], "fail"
    label = str(record.get("source_confidence_label") or record.get("research_board_confidence_label") or "")
    if label.lower() == "insufficient":
        return False, ["source confidence insufficient"], "fail"
    if status == "Single Source" or agreement.get("critical_single_source_fields"):
        return True, ["single-source fields present — manual review"], "warning"
    return True, [], "pass"


def _empty_desk_check(record: Dict[str, Any]) -> List[str]:
    missing = []
    for name in DESK_NAMES:
        desk = _desk(record, name)
        if not desk:
            missing.append(f"empty desk: {name}")
            continue
        summary_keys = {
            "fundamentals": "fundamentals_summary",
            "technical": "technical_summary",
            "catalyst_quartr": "catalyst_summary",
            "backtest": "backtest_summary",
            "options": "options_summary",
            "risk": "risk_summary",
        }
        sk = summary_keys.get(name)
        if sk and not desk.get(sk):
            missing.append(f"missing summary: {name}")
    return missing


def evaluate_evidence_completeness(record: Dict[str, Any]) -> Dict[str, Any]:
    """Return completeness flags and label for one ticker record."""
    fund_ok, fund_issues, fund_sev = _fundamentals_evidence_ok(record)
    tech_ok, tech_issues, tech_sev = _technical_evidence_ok(record)
    pat_ok, pat_issues, pat_sev = _pattern_evidence_ok(record)
    bt_ok, bt_issues, bt_sev = _backtest_evidence_ok(record)
    src_ok, src_issues, src_sev = _source_confidence_ok(record)
    desk_issues = _empty_desk_check(record)

    coverage = audit_ticker_coverage(record)
    coverage_label = coverage.get("data_coverage_label") or "Missing"
    coverage_ok = coverage_label not in ("Missing", "Weak")
    agreement = agreement_from_record(record)
    critical_single = list(agreement.get("critical_single_source_fields") or [])
    conflicting = list(agreement.get("conflicting_fields") or [])
    fetch_actions = [p.get("command_or_manual_action") for p in build_fetch_gap_plan(record)[:8]]

    all_issues = fund_issues + tech_issues + pat_issues + bt_issues + src_issues + desk_issues
    if not coverage_ok:
        all_issues.append(f"data coverage {coverage_label}")
    if critical_single:
        all_issues.append(f"critical single-source: {', '.join(critical_single[:4])}")
    if conflicting:
        all_issues.append(f"conflicting fields: {', '.join(conflicting[:4])}")

    manual = list(record.get("analyst_questions") or [])
    if all_issues or critical_single or conflicting:
        manual.append("Evidence completeness review required before promoting conviction.")

    components = [fund_ok, tech_ok, pat_ok, bt_ok, src_ok, coverage_ok]
    score = sum(1 for c in components if c) / len(components) * 100.0

    fail_sev = any(s == "fail" for s in (fund_sev, tech_sev, src_sev)) or desk_issues
    if fail_sev:
        label = "Failed"
    elif conflicting or src_sev == "fail":
        label = "Insufficient"
    elif not coverage_ok or critical_single or any(s == "warning" for s in (fund_sev, tech_sev, pat_sev, bt_sev, src_sev)):
        label = "Partial" if score >= 50 else "Insufficient"
    elif all_issues:
        label = "Usable With Warnings"
    else:
        label = "Complete"

    high_conviction_allowed = (
        fund_ok
        and tech_ok
        and bt_ok
        and src_ok
        and coverage_ok
        and not desk_issues
        and not conflicting
        and not critical_single
        and label in ("Complete", "Usable With Warnings")
        and (pat_ok or not (record.get("patterns") or record.get("matched_patterns")))
    )

    return {
        "fundamentals_evidence_complete": fund_ok and fund_sev != "fail",
        "technical_evidence_complete": tech_ok and tech_sev != "fail",
        "pattern_evidence_complete": pat_ok,
        "backtest_evidence_complete": bt_ok,
        "source_confidence_complete": src_ok,
        "data_coverage_complete": coverage_ok,
        "multi_source_agreement_complete": not conflicting and src_ok,
        "manual_review_required": bool(all_issues or not high_conviction_allowed or critical_single),
        "evidence_completeness_score": round(score, 1),
        "evidence_completeness_label": label,
        "high_conviction_allowed": high_conviction_allowed,
        "evidence_issues": all_issues,
        "missing_desks": [i.replace("empty desk: ", "") for i in desk_issues if i.startswith("empty desk")],
        "missing_critical_fields": coverage.get("desks", {}).get("fundamentals", {}).get("missing_fields", [])[:6],
        "critical_single_source_fields": critical_single,
        "conflicting_fields": conflicting,
        "recommended_fetch_actions": fetch_actions,
        "data_coverage_label": coverage_label,
        "data_coverage_score": coverage.get("data_coverage_score"),
        "capped_swing_thesis_note": (
            None
            if high_conviction_allowed
            else "Swing thesis capped — evidence incomplete for High Conviction"
        ),
    }


def cap_swing_thesis_grade(thesis_grade: str, completeness: Dict[str, Any]) -> str:
    if completeness.get("high_conviction_allowed"):
        return thesis_grade
    if thesis_grade == "High Conviction":
        return "Mixed / Research"
    return thesis_grade


def enrich_record_evidence_completeness(record: Dict[str, Any]) -> Dict[str, Any]:
    result = evaluate_evidence_completeness(record)
    record = dict(record)
    record.update(result)
    return record
