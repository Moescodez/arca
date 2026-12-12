"""VERIFY1E — Per-ticker evidence report."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.data.data_coverage_audit import audit_ticker_coverage
from src.data.fetch_gap_planner import build_fetch_gap_plan
from src.data.multi_source_fetcher import multi_source_check_ticker
from src.data.source_agreement import agreement_from_record
from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness
from src.reports.source_handles import build_source_handles
from src.verification.common import resolve_records, write_verification_artifacts
from src.verification.fundamentals_logic_verification import verify_fundamentals_record
from src.verification.pattern_logic_verification import verify_pattern_record
from src.verification.technical_logic_verification import verify_technical_record


def _md_table(rows: List[Dict[str, Any]], columns: List[str]) -> str:
    if not rows:
        return "_No rows — missing data — not scored._\n"
    header = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join("---" for _ in columns) + " |"
    body = []
    for row in rows:
        body.append("| " + " | ".join(str(row.get(c, "—")) for c in columns) + " |")
    return "\n".join([header, sep] + body) + "\n"


def build_evidence_report(record: Dict[str, Any], *, lookup=None, cached_only: bool = False) -> Dict[str, Any]:
    from src.backtest.accuracy_lookup import AccuracyLookup
    from src.opportunity.analyst_reports import enrich_analyst_reports

    rec = dict(record)
    if not cached_only:
        rec.update(enrich_analyst_reports(rec))
    reports = rec.get("analyst_reports") or {}
    board = rec.get("research_board_summary") or reports.get("research_board") or {}
    completeness = evaluate_evidence_completeness(rec)
    coverage = audit_ticker_coverage(rec)
    agreement = agreement_from_record(rec)
    gap_plan = build_fetch_gap_plan(rec)[:10]
    try:
        multi = {"status": "not_rechecked_on_page_read"} if cached_only else multi_source_check_ticker(str(rec.get("ticker") or ""), refresh=False)
    except Exception:
        multi = {"status": "check_skipped"}
    fund_v = verify_fundamentals_record(rec)
    tech_v = verify_technical_record(rec)
    lookup = lookup or AccuracyLookup.from_reports_dir("reports")
    pat_v = verify_pattern_record(rec, lookup=lookup)
    handles = build_source_handles()

    fund_evidence = fund_v.get("category_evidence") or []
    tech_evidence = tech_v.get("category_evidence") or []

    missing_all: List[str] = []
    missing_all.extend(fund_v.get("missing_categories") or [])
    missing_all.extend(tech_v.get("missing_technical_inputs") or [] if hasattr(tech_v, 'get') else [])
    missing_all.extend(reports.get("fundamentals", {}).get("missing_fundamental_inputs") or [])
    missing_all.extend(reports.get("technical", {}).get("missing_technical_inputs") or [])
    missing_all.extend(reports.get("catalyst_quartr", {}).get("missing_catalyst_inputs") or [])
    missing_all.extend(completeness.get("evidence_issues") or [])

    if completeness.get("high_conviction_allowed"):
        final_verdict = "Evidence sufficient for research promotion (manual review still required)"
    elif completeness.get("evidence_completeness_label") == "Failed":
        final_verdict = "Evidence failed — do not promote"
    else:
        final_verdict = "Evidence partial — manual review required"

    return {
        "ticker": rec.get("ticker"),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "executive_summary": {
            "classification": board.get("research_classification"),
            "consensus": board.get("analyst_consensus"),
            "evidence_completeness": completeness.get("evidence_completeness_label"),
            "evidence_score": completeness.get("evidence_completeness_score"),
            "data_coverage_label": coverage.get("data_coverage_label"),
            "source_agreement_status": agreement.get("source_agreement_status"),
            "final_verdict": final_verdict,
            "summary": board.get("final_research_summary"),
        },
        "data_coverage_summary": coverage,
        "multi_source_evidence": multi,
        "fundamentals_evidence_table": fund_evidence,
        "technical_evidence_table": tech_evidence,
        "pattern_evidence": pat_v,
        "backtest_evidence": reports.get("backtest") or {},
        "catalyst_evidence": reports.get("catalyst_quartr") or {},
        "options_risk_evidence": {
            "options": reports.get("options") or {},
            "risk": reports.get("risk") or {},
        },
        "source_confidence": {
            "source_confidence_score": rec.get("source_confidence_score"),
            "source_confidence_label": rec.get("source_confidence_label"),
            "source_agreement_status": rec.get("source_agreement_status"),
            "ohlcv_source": rec.get("ohlcv_source"),
            "price_source": rec.get("price_source"),
            "handles": handles.get("handles") or {},
        },
        "missing_data": sorted(set(str(m) for m in missing_all if m)),
        "fetch_gap_plan": gap_plan,
        "critical_single_source_fields": agreement.get("critical_single_source_fields"),
        "conflicting_fields": agreement.get("conflicting_fields"),
        "recommended_fetch_actions": completeness.get("recommended_fetch_actions") or [p.get("command_or_manual_action") for p in gap_plan[:6]],
        "manual_review_required": completeness.get("manual_review_required"),
        "manual_questions": board.get("questions_to_answer_before_deciding"),
        "evidence_completeness": completeness,
        "final_evidence_verdict": final_verdict,
    }


def format_evidence_report_markdown(report: Dict[str, Any]) -> str:
    t = report.get("ticker") or "TICKER"
    exec_s = report.get("executive_summary") or {}
    coverage = report.get("data_coverage_summary") or {}
    multi = report.get("multi_source_evidence") or {}
    lines = [
        f"# Evidence Report — {t}",
        "",
        f"**Generated:** {report.get('generated_at')}",
        "",
        "## 1. Executive Evidence Summary",
        "",
        f"- **Classification:** {exec_s.get('classification')}",
        f"- **Consensus:** {exec_s.get('consensus')}",
        f"- **Evidence completeness:** {exec_s.get('evidence_completeness')} ({exec_s.get('evidence_score')})",
        f"- **Data coverage:** {exec_s.get('data_coverage_label')}",
        f"- **Source agreement:** {exec_s.get('source_agreement_status')}",
        f"- **Verdict:** {exec_s.get('final_verdict')}",
        "",
        str(exec_s.get("summary") or "")[:1500],
        "",
        "## 2. Data Coverage Summary",
        "",
        f"- **Overall:** {coverage.get('data_coverage_label')} ({coverage.get('data_coverage_score')})",
        "",
        "## 3. Multi-Source Evidence",
        "",
        f"- **Price status:** {(multi.get('price') or {}).get('status', '—')}",
        f"- **OHLCV status:** {(multi.get('ohlcv') or {}).get('status', '—')}",
        f"- **Fundamentals status:** {(multi.get('fundamentals') or {}).get('status', '—')}",
        "",
        "## 4. Fundamentals Evidence Table",
        "",
        _md_table(
            report.get("fundamentals_evidence_table") or [],
            ["category", "weight", "score", "evidence", "missing_data", "warning"],
        ),
        "## 5. Technical Evidence Table",
        "",
        _md_table(
            report.get("technical_evidence_table") or [],
            ["category", "weight", "score", "evidence", "missing_data", "warning"],
        ),
        "## 6. Pattern Evidence",
        "",
    ]
    pat = report.get("pattern_evidence") or {}
    lines.extend([
        f"- **Detected patterns:** {', '.join(pat.get('detected_patterns') or []) or 'none'}",
        f"- **Primary pattern:** {pat.get('primary_pattern') or '—'}",
        f"- **Dependability:** {pat.get('pattern_dependability_label') or '—'}",
        f"- **Win rate / sample:** {pat.get('historical_win_rate')} / {pat.get('historical_sample_size')}",
        f"- **False breakout:** {pat.get('false_breakout_rate')}",
        f"- **Warning:** {pat.get('pattern_warning') or '—'}",
        "",
        "## 7. Backtest Evidence",
        "",
    ])
    bt = report.get("backtest_evidence") or {}
    for k in ("backtest_edge_label", "historical_win_rate", "sample_size", "false_breakout_rate", "backtest_summary"):
        lines.append(f"- **{k}:** {bt.get(k, '—')}")
    lines.extend(["", "## 8. Catalyst Evidence", ""])
    cat = report.get("catalyst_evidence") or {}
    for k in ("catalyst_label", "catalyst_score", "move_driver", "catalyst_summary"):
        lines.append(f"- **{k}:** {str(cat.get(k, '—'))[:300]}")
    lines.extend(["", "## 9. Options / Risk Evidence", ""])
    opts = (report.get("options_risk_evidence") or {}).get("options") or {}
    risk = (report.get("options_risk_evidence") or {}).get("risk") or {}
    lines.append(f"- **Options:** {opts.get('options_label')} — {str(opts.get('options_summary', ''))[:200]}")
    lines.append(f"- **Risk:** {risk.get('risk_label')} — {str(risk.get('risk_summary', ''))[:200]}")
    lines.extend(["", "## 10. Source Confidence", ""])
    src = report.get("source_confidence") or {}
    for k, v in src.items():
        if k == "handles":
            continue
        lines.append(f"- **{k}:** {v}")
    lines.append("\n**Source handles:**")
    for k, v in (src.get("handles") or {}).items():
        lines.append(f"- {k}: `{v}`")
    lines.extend(["", "## 11. Missing Data", ""])
    missing = report.get("missing_data") or []
    if missing:
        for m in missing[:20]:
            lines.append(f"- {m}")
    else:
        lines.append("- None flagged beyond category-level gaps.")
    lines.extend(["", "## 12. Fetch Gap Plan", ""])
    for p in report.get("fetch_gap_plan") or []:
        lines.append(f"- {p.get('missing_field')}: {p.get('command_or_manual_action')}")
    lines.extend(["", "## 13. Manual Review Required", ""])
    lines.append(f"**Required:** {'yes' if report.get('manual_review_required') else 'no'}")
    lines.append(str(report.get("manual_questions") or ""))
    lines.extend(["", "## 14. Final Evidence Verdict", "", report.get("final_evidence_verdict", ""), ""])
    lines.append("---\n*Research only — not trade advice.*")
    return "\n".join(lines)


def run_evidence_report(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
    top: Optional[int] = None,
) -> Dict[str, Any]:
    records, source = resolve_records(ticker=ticker, latest=latest, top=top)
    if not records:
        return {"error": "No records found", "source_path": source}

    reports = [build_evidence_report(r) for r in records]
    payload = {
        "title": "Evidence Report (VERIFY1E)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "reports": reports,
    }

    if ticker and len(reports) == 1:
        t = str(ticker).upper()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        from src.verification.common import REPORTS

        REPORTS.mkdir(parents=True, exist_ok=True)
        md = REPORTS / f"evidence_report_{t}_{ts}.md"
        js = REPORTS / f"evidence_report_{t}_{ts}.json"
        md.write_text(format_evidence_report_markdown(reports[0]), encoding="utf-8")
        import json

        js.write_text(json.dumps(reports[0], indent=2, default=str), encoding="utf-8")
        payload["report_paths"] = {"markdown": str(md), "json": str(js)}
    else:
        md, js = write_verification_artifacts("evidence_report_batch", payload)
        payload["report_paths"] = {"markdown": md, "json": js}

    return payload


def format_evidence_report_console(payload: Dict[str, Any]) -> str:
    lines = ["", "EVIDENCE REPORT (VERIFY1E)", "=" * 50]
    if payload.get("error"):
        lines.append(payload["error"])
        return "\n".join(lines)
    for rep in payload.get("reports") or []:
        ex = rep.get("executive_summary") or {}
        lines.append(
            f"  {rep.get('ticker')} — {ex.get('evidence_completeness')} | {ex.get('final_verdict')}"
        )
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
