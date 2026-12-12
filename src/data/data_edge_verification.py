"""DATAEDGE1 — Master data edge verification orchestrator."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.data.data_coverage_audit import run_data_coverage_audit, write_data_coverage_audit
from src.data.fetch_gap_planner import run_fetch_gap_plan, write_fetch_gap_plan
from src.data.multi_source_fetcher import multi_source_check_ticker
from src.data.source_agreement import agreement_from_record
from src.data.source_health_check import run_source_health_check, write_source_health_check
from src.verification.analyst_engine_verification import run_analyst_engine_verification
from src.verification.common import REPORTS, resolve_records
from src.verification.evidence_report import run_evidence_report
from src.verification.fundamentals_logic_verification import run_fundamentals_logic_verification
from src.verification.pattern_logic_verification import run_pattern_logic_verification
from src.verification.technical_logic_verification import run_technical_logic_verification


def _path_from(obj: Any, key: str = "markdown") -> Optional[str]:
    if not isinstance(obj, dict):
        return None
    paths = obj.get("report_paths") or {}
    if isinstance(paths, dict):
        return paths.get(key) or paths.get("md") or paths.get("md_path")
    return None


def _artifact_line(label: str, path: Optional[str]) -> str:
    if path:
        return f"{label}: {path}"
    return f"{label}: missing — manual review required"


def format_data_edge_verification_markdown(payload: Dict[str, Any]) -> str:
    verdict = payload.get("DATA_EDGE_VERIFIED") or payload.get("verdict") or "NO"
    source = payload.get("source_path")
    meta = payload.get("artifact_metadata") or {}

    lines = [
        "# Data Edge Verification (DATAEDGE1)",
        "",
        f"Generated: {payload.get('generated_at', '')}",
        f"Verdict: {verdict}",
        _artifact_line("Source Research Board", source if source and "missing" not in str(source).lower() else None),
        _artifact_line("Source Health Report", meta.get("source_health")),
        _artifact_line("Data Coverage Audit", meta.get("data_coverage")),
        _artifact_line("Fetch Gap Plan", meta.get("fetch_gap_plan")),
        _artifact_line("Analyst Audit", meta.get("analyst_audit")),
        _artifact_line("Top 5 Report", meta.get("top5_report")),
        f"Market Summary: {meta.get('market_summary', 'skipped')}",
        "",
    ]
    if payload.get("summary"):
        lines.extend(["## Summary", "", str(payload["summary"]), ""])
    sub = payload.get("sub_status") or {}
    if sub:
        lines.extend(["## Sub-Status", ""])
        for k, v in sub.items():
            lines.append(f"- {k}: {v}")
        lines.append("")
    return "\n".join(lines)


def _write_data_edge_verification(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"data_edge_verification_{ts}.json"
    md_path = REPORTS / f"data_edge_verification_{ts}.md"
    md_path.write_text(format_data_edge_verification_markdown(payload), encoding="utf-8")
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return {"markdown": str(md_path), "json": str(json_path)}


def _run_multi_source_latest(top: int = 10) -> Dict[str, Any]:
    records, source = resolve_records(latest=True, top=top)
    checks = []
    for rec in records:
        try:
            checks.append(multi_source_check_ticker(str(rec.get("ticker") or ""), refresh=False))
        except Exception as exc:
            checks.append({"ticker": rec.get("ticker"), "status": "ERROR", "error": str(exc)})
    return {"source_path": source, "checks": checks, "count": len(checks)}


def _run_source_agreement_latest() -> Dict[str, Any]:
    records, source = resolve_records(latest=True)
    rows = [agreement_from_record(r) for r in records[:51]]
    conflicts = sum(1 for r in rows if r.get("source_agreement_status") == "Conflict")
    return {
        "source_path": source,
        "tickers": rows[:20],
        "conflict_count": conflicts,
        "summary": f"{conflicts} tickers with source conflict",
    }


def run_verify_data_edge(*, latest: bool = True) -> Dict[str, Any]:
    _, board_source = resolve_records(latest=True)

    health = run_source_health_check()
    health_paths = write_source_health_check(health)

    multi = _run_multi_source_latest(top=10)
    agreement = _run_source_agreement_latest()

    coverage = run_data_coverage_audit(latest=True, top=10)
    coverage_paths = write_data_coverage_audit(coverage)
    coverage["report_paths"] = coverage_paths

    gap = run_fetch_gap_plan(latest=True, top=10)
    gap_paths = write_fetch_gap_plan(gap)
    gap["report_paths"] = gap_paths

    fund = run_fundamentals_logic_verification(latest=True)
    tech = run_technical_logic_verification(latest=True)
    pat = run_pattern_logic_verification(latest=True)
    analyst = run_analyst_engine_verification(latest=True)
    evidence = run_evidence_report(latest=True, top=5)

    source_path = (
        board_source
        or coverage.get("source_path")
        or fund.get("source_path")
        or multi.get("source_path")
    )

    rank_status = "skipped"
    top5_status = "skipped"
    top5_md_path: Optional[str] = None
    market_status = "skipped"
    try:
        from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

        ranked = rank_top_candidates_from_latest(top_n=5)
        rank_status = "ok" if ranked.get("candidates") else "empty"
    except Exception as exc:
        rank_status = f"error:{exc}"

    try:
        from src.pro_dashboard.top5_dashboard import write_top5_dashboard

        top5_payload = write_top5_dashboard()
        top5_md_path = top5_payload.get("md_path")
        top5_status = "ok"
    except Exception as exc:
        top5_status = f"error:{exc}"

    try:
        from src.pro_dashboard.market_summary import write_market_summary

        ms = write_market_summary(tickers=["AMD", "NVDA", "PLTR", "SPY", "QQQ"])
        if ms.get("malformed_data_warnings"):
            market_status = "warning"
        else:
            market_status = "generated"
    except Exception as exc:
        market_status = f"error:{exc}"

    sub = {
        "source_health": health.get("overall_status"),
        "multi_source_check": "ok" if multi.get("checks") else "empty",
        "source_agreement": "WARNING" if agreement.get("conflict_count") else "ok",
        "data_coverage": coverage.get("tickers", [{}])[0].get("data_coverage_label") if coverage.get("tickers") else "Missing",
        "fundamentals_logic": fund.get("verdict"),
        "technical_logic": tech.get("verdict"),
        "pattern_logic": pat.get("verdict"),
        "analyst_engine": analyst.get("ANALYST_ENGINE_VERIFIED"),
        "rank_top_candidates": rank_status,
        "top5_dashboard": top5_status,
        "market_summary": market_status,
    }

    fails = [
        sub["source_health"] in ("NOT_CONFIGURED",),
        sub["fundamentals_logic"] == "FAIL" and sub["technical_logic"] == "FAIL",
        analyst.get("ANALYST_ENGINE_VERIFIED") == "NO" and sub["data_coverage"] == "Missing",
    ]
    if any(fails):
        verdict = "NO"
    elif any(
        v in ("WARNING", "FAIL", "NO")
        for v in (
            sub["fundamentals_logic"],
            sub["technical_logic"],
            sub["pattern_logic"],
            sub["analyst_engine"],
        )
    ):
        verdict = "WARNING"
    else:
        verdict = "YES"

    payload = {
        "title": "Data Edge Verification (DATAEDGE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "DATA_EDGE_VERIFIED": verdict,
        "verdict": verdict,
        "source_path": source_path,
        "artifact_metadata": {
            "source_health": health_paths.get("markdown") or health_paths.get("md"),
            "data_coverage": coverage_paths.get("markdown") or coverage_paths.get("md"),
            "fetch_gap_plan": gap_paths.get("markdown") or gap_paths.get("md"),
            "analyst_audit": _path_from(analyst) or _path_from(analyst.get("full_report_paths")),
            "top5_report": top5_md_path,
            "market_summary": market_status,
        },
        "sub_status": sub,
        "source_health": health,
        "source_health_paths": health_paths,
        "multi_source_check": multi,
        "source_agreement": agreement,
        "data_coverage": coverage,
        "fetch_gap_plan": gap,
        "fundamentals_verification": fund.get("verdict"),
        "technical_verification": tech.get("verdict"),
        "pattern_verification": pat.get("verdict"),
        "analyst_engine": analyst.get("ANALYST_ENGINE_VERIFIED"),
        "evidence_report_paths": evidence.get("report_paths"),
        "summary": f"DATA EDGE VERIFIED: {verdict}",
    }

    paths = _write_data_edge_verification(payload)
    payload["report_paths"] = paths
    return payload


def format_verify_data_edge_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "DATA EDGE VERIFICATION (DATAEDGE1)",
        "=" * 50,
        f"DATA EDGE VERIFIED: {payload.get('DATA_EDGE_VERIFIED')}",
        "",
    ]
    for k, v in (payload.get("sub_status") or {}).items():
        lines.append(f"  {k}: {v}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"\nReport: {paths['markdown']}")
    return "\n".join(lines)
