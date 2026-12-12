"""VERIFY1H — Master analyst engine verification orchestrator."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.analyst.analyst_execution_audit import run_analyst_execution_audit
from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness
from src.verification.common import resolve_records, write_verification_artifacts
from src.verification.fundamentals_logic_verification import run_fundamentals_logic_verification
from src.verification.pattern_logic_verification import run_pattern_logic_verification
from src.verification.technical_logic_verification import run_technical_logic_verification


def _check_dashboard_evidence() -> Dict[str, Any]:
    from src.app.research_dashboard import build_research_row, load_latest_research_records

    records, source, _ = load_latest_research_records()
    if not records:
        return {"verdict": "FAIL", "checks": {"has_records": False}, "warnings": ["no research records"]}

    row = build_research_row(records[0])
    required = (
        "evidence_completeness_label",
        "backtest_edge_label",
        "fundamentals_label",
        "technical_grade",
        "source_confidence_label",
        "manual_review_required",
        "support_pattern_evidence",
    )
    checks = {f"row_has_{k}": k in row for k in required}
    checks["has_records"] = True
    missing = [k for k in required if k not in row]
    verdict = "PASS" if not missing else "WARNING" if len(missing) <= 2 else "FAIL"
    return {
        "verdict": verdict,
        "checks": checks,
        "warnings": [f"missing dashboard field: {m}" for m in missing],
        "source_path": source,
        "sample_ticker": row.get("ticker"),
    }


def _check_notion_dossier_evidence() -> Dict[str, Any]:
    from src.integrations.notion_ticker_research_pages import build_ticker_dossier_markdown
    from src.opportunity.research_board_export import ensure_analyst_reports

    records, source = resolve_records(latest=True)
    if not records:
        return {"verdict": "FAIL", "warnings": ["no records for dossier check"]}

    rec = ensure_analyst_reports(records[0])
    md = build_ticker_dossier_markdown(rec, audit_status="VERIFY1")
    required_sections = (
        "Evidence Summary",
        "Data Coverage Summary",
        "Multi-Source Evidence",
        "Fundamentals Analyst Evidence",
        "Technical Analyst Evidence",
        "Pattern / Backtest Evidence",
        "Fetch Gap Plan",
        "Manual Review Checklist",
    )
    missing = [s for s in required_sections if s not in md]
    checks = {f"section_{s.replace(' ', '_').lower()}": s in md for s in required_sections}
    verdict = "PASS" if not missing else "WARNING" if len(missing) <= 2 else "FAIL"
    return {
        "verdict": verdict,
        "checks": checks,
        "warnings": [f"missing dossier section: {m}" for m in missing],
        "source_path": source,
        "markdown_length": len(md),
    }


def _check_evidence_completeness_gate(*, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not records:
        return {"verdict": "FAIL", "summary": "no records", "tickers": []}

    tickers_out = []
    fail_count = 0
    for rec in records[:51]:
        comp = evaluate_evidence_completeness(rec)
        tickers_out.append(
            {
                "ticker": rec.get("ticker"),
                "label": comp.get("evidence_completeness_label"),
                "high_conviction_allowed": comp.get("high_conviction_allowed"),
                "issues": comp.get("evidence_issues"),
            }
        )
        if comp.get("evidence_completeness_label") == "Failed":
            fail_count += 1

    if fail_count == len(tickers_out):
        verdict = "FAIL"
    elif fail_count > 0:
        verdict = "WARNING"
    else:
        blocked_hc = sum(1 for t in tickers_out if not t.get("high_conviction_allowed"))
        verdict = "WARNING" if blocked_hc > len(tickers_out) * 0.5 else "PASS"

    return {
        "verdict": verdict,
        "summary": f"{fail_count}/{len(tickers_out)} failed; HC blocked={sum(1 for t in tickers_out if not t.get('high_conviction_allowed'))}",
        "tickers": tickers_out[:10],
    }


def run_analyst_engine_verification(*, latest: bool = True) -> Dict[str, Any]:
    """Run VERIFY1A–H checks and produce consolidated verdict."""
    fund = run_fundamentals_logic_verification(latest=latest)
    tech = run_technical_logic_verification(latest=latest)
    pat = run_pattern_logic_verification(latest=latest)
    audit = run_analyst_execution_audit()
    records, source = resolve_records(latest=True)
    completeness = _check_evidence_completeness_gate(records=records)
    dashboard = _check_dashboard_evidence()
    notion = _check_notion_dossier_evidence()

    sub_verdicts = {
        "Fundamentals Logic": fund.get("verdict", "FAIL"),
        "Technical Logic": tech.get("verdict", "FAIL"),
        "Pattern Logic": pat.get("verdict", "FAIL"),
        "Analyst Audit": audit.analyst_pipeline_status,
        "Evidence Completeness": completeness.get("verdict", "FAIL"),
        "Dashboard Evidence": dashboard.get("verdict", "FAIL"),
        "Notion Dossier Evidence": notion.get("verdict", "FAIL"),
    }

    if any(v == "FAIL" for v in sub_verdicts.values()):
        engine_verified = "NO"
    elif any(v == "WARNING" for v in sub_verdicts.values()):
        engine_verified = "NO"
    else:
        engine_verified = "YES"

    payload = {
        "title": "Analyst Engine Verification (VERIFY1H)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "ANALYST_ENGINE_VERIFIED": engine_verified,
        "sub_verdicts": sub_verdicts,
        "verdict": "PASS" if engine_verified == "YES" else "WARNING" if "FAIL" not in sub_verdicts.values() else "FAIL",
        "fundamentals_verification": {"verdict": fund.get("verdict"), "report": fund.get("report_paths")},
        "technical_verification": {"verdict": tech.get("verdict"), "report": tech.get("report_paths")},
        "pattern_verification": {"verdict": pat.get("verdict"), "report": pat.get("report_paths")},
        "analyst_audit": {
            "verdict": audit.analyst_pipeline_status,
            "total_tickers": audit.total_tickers,
            "failed_tickers": audit.failed_tickers[:10],
        },
        "evidence_completeness": completeness,
        "dashboard_evidence": dashboard,
        "notion_dossier_evidence": notion,
        "summary": (
            f"Engine verified: {engine_verified}. "
            + "; ".join(f"{k}: {v}" for k, v in sub_verdicts.items())
        ),
    }

    md, js = write_verification_artifacts("analyst_engine_verification", payload)
    payload["report_paths"] = {"markdown": md, "json": js}

    full_payload = {
        **payload,
        "title": "Full Analyst Logic Verification Report",
    }
    fmd, fjs = write_verification_artifacts("full_analyst_logic_verification_report", full_payload)
    payload["full_report_paths"] = {"markdown": fmd, "json": fjs}
    return payload


def format_analyst_engine_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "ANALYST ENGINE VERIFICATION (VERIFY1H)",
        "=" * 50,
        f"ANALYST ENGINE VERIFIED: {payload.get('ANALYST_ENGINE_VERIFIED')}",
        "",
    ]
    for k, v in (payload.get("sub_verdicts") or {}).items():
        lines.append(f"  {k}: {v}")
    lines.append("")
    lines.append(payload.get("summary", ""))
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    full = payload.get("full_report_paths") or {}
    if full.get("markdown"):
        lines.append(f"Full report: {full['markdown']}")
    return "\n".join(lines)
