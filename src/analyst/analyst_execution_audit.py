"""
Analyst pipeline execution audit — verify desk outputs on latest Research Board records.

Research-only; does not call external APIs or modify scoring.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.opportunity.research_board_export import (
    ensure_analyst_reports,
    find_latest_research_board_json,
    load_records_from_full_json,
    research_board_row,
)

DESK_NAMES: Tuple[str, ...] = (
    "fundamentals",
    "technical",
    "catalyst_quartr",
    "backtest",
    "options",
    "risk",
)

DATA_INTELLIGENCE_DESK = "data_intelligence"
ALL_DESK_NAMES: Tuple[str, ...] = DESK_NAMES + (DATA_INTELLIGENCE_DESK,)

PLACEHOLDER_MARKERS: Tuple[str, ...] = (
    "no accuracy report attached",
    "not scored from transcript",
    "placeholder",
    "not on file",
    "missing —",
    "no quartr or sec",
)

ETF_FOUNDATION_LABEL = "ETF / Foundation N/A"
SECRET_PATTERNS = (
    re.compile(r"ntn_[a-zA-Z0-9]+"),
    re.compile(r"sk-[a-zA-Z0-9]+"),
)

DESK_REQUIRED_KEYS: Dict[str, Tuple[str, ...]] = {
    "fundamentals": (
        "foundation_label",
        "company_label",
        "fundamentals_summary",
        "fundamentals_score",
    ),
    "technical": (
        "technical_grade",
        "technical_score",
        "technical_summary",
        "technical_bias",
    ),
    "catalyst_quartr": (
        "catalyst_label",
        "catalyst_score",
        "catalyst_summary",
        "move_driver",
    ),
    "backtest": ("backtest_edge_label", "backtest_summary"),
    "options": ("options_label", "options_summary"),
    "risk": ("risk_label", "risk_summary"),
}

PROVENANCE_FIELDS: Tuple[str, ...] = (
    "ohlcv_source",
    "price_source",
    "cache_used",
    "source_agreement_status",
)

MISSING_DATA_FIELDS: Tuple[str, ...] = (
    "missing_fundamental_inputs",
    "missing_technical_inputs",
    "missing_catalyst_inputs",
)


@dataclass
class DeskAuditDetail:
    desk: str
    status: str
    score_or_label: str
    evidence_summary: str
    strengths: str
    risks: str
    missing_data: str
    source_confidence: str
    manual_questions: str
    source_handles: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "desk": self.desk,
            "status": self.status,
            "score_or_label": self.score_or_label,
            "evidence_summary": self.evidence_summary,
            "strengths": self.strengths,
            "risks": self.risks,
            "missing_data": self.missing_data,
            "source_confidence": self.source_confidence,
            "manual_questions": self.manual_questions,
            "source_handles": self.source_handles,
        }


@dataclass
class TickerAudit:
    ticker: str
    complete: bool
    desks_passed: List[str]
    desks_missing: List[str]
    missing_required_fields: List[str]
    source_confidence_present: bool
    manual_review_questions_present: bool
    final_summary_present: bool
    execution_status: str
    warnings: List[str] = field(default_factory=list)
    desk_details: List[DeskAuditDetail] = field(default_factory=list)
    top5_eligible: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "complete": self.complete,
            "desks_passed": self.desks_passed,
            "desks_missing": self.desks_missing,
            "missing_required_fields": self.missing_required_fields,
            "source_confidence_present": self.source_confidence_present,
            "manual_review_questions_present": self.manual_review_questions_present,
            "final_summary_present": self.final_summary_present,
            "execution_status": self.execution_status,
            "warnings": self.warnings,
            "desk_details": [d.to_dict() for d in self.desk_details],
            "top5_eligible": self.top5_eligible,
        }


@dataclass
class AnalystExecutionAuditResult:
    json_path: Optional[str]
    source_path: Optional[str]
    total_tickers: int
    tickers: List[TickerAudit]
    analyst_pipeline_status: str
    failed_tickers: List[str]
    warnings: List[str]
    recommended_next_fix: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "json_path": self.json_path,
            "source_path": self.source_path,
            "total_tickers": self.total_tickers,
            "analyst_pipeline_status": self.analyst_pipeline_status,
            "failed_tickers": self.failed_tickers,
            "warnings": self.warnings,
            "recommended_next_fix": self.recommended_next_fix,
            "tickers": [t.to_dict() for t in self.tickers],
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _is_filled(value: Any) -> bool:
    return bool(str(value or "").strip())


def _is_etf_record(record: Dict[str, Any]) -> bool:
    reports = record.get("analyst_reports") or {}
    fund = reports.get("fundamentals") or {}
    label = str(
        fund.get("foundation_label")
        or fund.get("company_label")
        or record.get("fundamentals_foundation_label")
        or record.get("company_evaluation_label")
        or ""
    )
    if ETF_FOUNDATION_LABEL in label:
        return True
    category = str(record.get("category") or "")
    theme = str(record.get("theme") or "")
    combined = f"{category} {theme}".upper()
    return "ETF" in combined or "LEVERAGED" in combined


def _desk_present(desk: Dict[str, Any], keys: Sequence[str]) -> bool:
    if not desk:
        return False
    return any(_is_filled(desk.get(k)) for k in keys)


def _looks_like_placeholder(text: str) -> bool:
    lower = str(text or "").lower().strip()
    if not lower or lower in ("—", "-", "n/a", "unknown"):
        return True
    return any(marker in lower for marker in PLACEHOLDER_MARKERS)


def _desk_audit_detail(
    desk_name: str,
    desk: Dict[str, Any],
    export_row: Dict[str, str],
    *,
    keys: Sequence[str],
) -> DeskAuditDetail:
    present = _desk_present(desk, keys)
    summary = (
        desk.get("fundamentals_summary")
        or desk.get("technical_summary")
        or desk.get("catalyst_summary")
        or desk.get("backtest_summary")
        or desk.get("options_summary")
        or desk.get("risk_summary")
        or ""
    )
    label = ""
    for k in keys:
        if _is_filled(desk.get(k)):
            label = str(desk.get(k))
            break
    if not label:
        label = str(export_row.get(keys[0]) if keys else "")

    placeholder = _looks_like_placeholder(str(summary)) and not _is_filled(label)
    if not present:
        status = "FAIL"
    elif placeholder:
        status = "FAIL"
    elif _looks_like_placeholder(str(summary)) and present:
        status = "WARNING"
    elif desk.get("missing_fundamental_inputs") or desk.get("missing_technical_inputs") or desk.get("missing_catalyst_inputs"):
        status = "WARNING"
    else:
        status = "PASS"

    return DeskAuditDetail(
        desk=desk_name,
        status=status,
        score_or_label=label or "—",
        evidence_summary=str(summary)[:300] if summary else "—",
        strengths=str(
            desk.get("top_fundamental_strengths")
            or desk.get("top_technical_strengths")
            or desk.get("top_catalyst_strengths")
            or export_row.get("key_strengths")
            or ""
        )[:200],
        risks=str(
            desk.get("top_fundamental_risks")
            or desk.get("top_technical_risks")
            or desk.get("top_catalyst_risks")
            or export_row.get("key_risks")
            or ""
        )[:200],
        missing_data=str(
            desk.get("missing_fundamental_inputs")
            or desk.get("missing_technical_inputs")
            or desk.get("missing_catalyst_inputs")
            or ""
        ),
        source_confidence=str(desk.get("confidence_explanation") or export_row.get("source_confidence_label") or ""),
        manual_questions=str(desk.get("manual_questions") or export_row.get("questions_to_answer_before_deciding") or ""),
        source_handles=["@ResearchBoardJSON", "@AnalystAudit"],
    )


def _source_confidence_present(record: Dict[str, Any], reports: Dict[str, Any]) -> bool:
    if _is_filled(record.get("source_confidence_score")):
        return True
    if _is_filled(record.get("source_confidence_label")):
        return True
    if _is_filled(record.get("source_agreement_status")):
        return True
    data_intel = reports.get("data_intelligence") or record.get("data_intelligence") or {}
    if _is_filled(data_intel.get("source_confidence_score")):
        return True
    if _is_filled(data_intel.get("source_confidence_label")):
        return True
    return False


def _provenance_present(record: Dict[str, Any], export_row: Dict[str, str]) -> bool:
    for key in PROVENANCE_FIELDS:
        if _is_filled(record.get(key)) or _is_filled(export_row.get(key)):
            return True
    data_sources = record.get("data_sources")
    if isinstance(data_sources, dict) and any(_is_filled(v) for v in data_sources.values()):
        return True
    return False


def _missing_data_explicit(
    record: Dict[str, Any],
    reports: Dict[str, Any],
    export_row: Dict[str, str],
    *,
    is_etf: bool,
) -> Tuple[bool, List[str]]:
    """Check #10 — missing-data fields are present and explicit (not silently absent)."""
    gaps: List[str] = []
    fund = reports.get("fundamentals") or {}
    tech = reports.get("technical") or {}
    cat = reports.get("catalyst_quartr") or {}

    checks = [
        ("missing_fundamental_inputs", fund, export_row, is_etf),
        ("missing_technical_inputs", tech, export_row, False),
        ("missing_catalyst_inputs", cat, export_row, False),
    ]
    for field_name, desk, row, skip_if_etf in checks:
        if skip_if_etf and is_etf:
            continue
        in_desk = field_name in desk
        in_row = field_name in row
        in_record = field_name in record
        if not (in_desk or in_row or in_record):
            gaps.append(field_name)
    return len(gaps) == 0, gaps


def _final_summary_present(record: Dict[str, Any], reports: Dict[str, Any], export_row: Dict[str, str]) -> bool:
    board = reports.get("research_board") or record.get("research_board_summary") or {}
    if _is_filled(board.get("final_research_summary")):
        return True
    if _is_filled(export_row.get("final_research_summary")):
        return True
    if _is_filled(board.get("research_classification")) and _is_filled(board.get("analyst_consensus")):
        return True
    return False


def _manual_review_questions_present(
    record: Dict[str, Any],
    reports: Dict[str, Any],
    export_row: Dict[str, str],
) -> bool:
    board = reports.get("research_board") or record.get("research_board_summary") or {}
    if _is_filled(board.get("questions_to_answer_before_deciding")):
        return True
    if _is_filled(export_row.get("questions_to_answer_before_deciding")):
        return True
    if _is_filled(record.get("next_manual_check")) or _is_filled(export_row.get("next_manual_check")):
        return True
    return False


def audit_ticker_record(record: Dict[str, Any]) -> TickerAudit:
    """Run checks 1–10 for one ranked record."""
    rec = ensure_analyst_reports(record)
    reports = rec.get("analyst_reports") or {}
    category = rec.get("category") or (rec.get("categories") or ["Custom Watchlist"])[0]
    export_row = research_board_row(rec, str(category))
    ticker = str(rec.get("ticker") or "UNKNOWN").upper()
    is_etf = _is_etf_record(rec)

    desks_passed: List[str] = []
    desks_missing: List[str] = []
    missing_required: List[str] = []
    warnings: List[str] = []

    for desk_name in DESK_NAMES:
        desk = reports.get(desk_name) or {}
        keys = DESK_REQUIRED_KEYS[desk_name]
        if desk_name == "fundamentals" and is_etf:
            if _desk_present(desk, keys) or _is_filled(desk.get("foundation_label")):
                desks_passed.append(desk_name)
            else:
                desks_missing.append(desk_name)
            continue
        if _desk_present(desk, keys):
            desks_passed.append(desk_name)
        else:
            desks_missing.append(desk_name)
            missing_required.append(f"{desk_name}_desk")

    source_ok = _source_confidence_present(rec, reports)
    if not source_ok:
        missing_required.append("source_confidence")

    final_ok = _final_summary_present(rec, reports, export_row)
    if not final_ok:
        missing_required.append("final_research_summary")

    provenance_ok = _provenance_present(rec, export_row)
    if not provenance_ok:
        missing_required.append("source_provenance")
        warnings.append("source provenance fields missing — verify data pipeline")

    missing_explicit, missing_gaps = _missing_data_explicit(rec, reports, export_row, is_etf=is_etf)
    if not missing_explicit:
        missing_required.extend(missing_gaps)
        warnings.append("missing-data warning fields not explicit")

    manual_ok = _manual_review_questions_present(rec, reports, export_row)

    desk_details: List[DeskAuditDetail] = []
    for desk_name in DESK_NAMES:
        desk = reports.get(desk_name) or {}
        desk_details.append(
            _desk_audit_detail(desk_name, desk, export_row, keys=DESK_REQUIRED_KEYS[desk_name])
        )
    data_intel = reports.get("data_intelligence") or rec.get("data_intelligence") or {}
    desk_details.append(
        DeskAuditDetail(
            desk=DATA_INTELLIGENCE_DESK,
            status="PASS" if source_ok else "FAIL",
            score_or_label=str(export_row.get("source_confidence_score") or export_row.get("source_confidence_label") or ""),
            evidence_summary=str(export_row.get("source_agreement_status") or ""),
            strengths="",
            risks="",
            missing_data="" if source_ok else "source_confidence",
            source_confidence=str(export_row.get("source_confidence_label") or ""),
            manual_questions="",
            source_handles=["@DataIntelligence", "@ResearchBoardJSON"],
        )
    )

    placeholder_desks = [d.desk for d in desk_details if d.status == "FAIL" and d.desk in DESK_NAMES]
    weak_desks = [d.desk for d in desk_details if d.status == "WARNING" and d.desk in DESK_NAMES]
    if placeholder_desks:
        warnings.append(f"placeholder or empty desks: {', '.join(placeholder_desks)}")
    if weak_desks:
        warnings.append(f"desk warnings: {', '.join(weak_desks)}")

    complete = not desks_missing and source_ok and final_ok and provenance_ok and missing_explicit

    if desks_missing or not source_ok or not final_ok or placeholder_desks:
        status = "FAIL"
    elif not provenance_ok or not missing_explicit or warnings:
        status = "WARNING"
    else:
        status = "PASS"

    top5_eligible = status in ("PASS", "WARNING") and not placeholder_desks and final_ok

    return TickerAudit(
        ticker=ticker,
        complete=complete,
        desks_passed=desks_passed,
        desks_missing=desks_missing,
        missing_required_fields=missing_required,
        source_confidence_present=source_ok,
        manual_review_questions_present=manual_ok,
        final_summary_present=final_ok,
        execution_status=status,
        warnings=warnings,
        desk_details=desk_details,
        top5_eligible=top5_eligible,
    )


def _dedupe_records_by_ticker(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_ticker: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        ticker = str(rec.get("ticker") or "").upper()
        if not ticker:
            continue
        if ticker not in by_ticker:
            by_ticker[ticker] = rec
    return list(by_ticker.values())


def run_analyst_execution_audit(
    *,
    json_path: Optional[Path] = None,
) -> AnalystExecutionAuditResult:
    path = json_path or find_latest_research_board_json()
    if not path or not path.exists():
        return AnalystExecutionAuditResult(
            json_path=None,
            source_path=None,
            total_tickers=0,
            tickers=[],
            analyst_pipeline_status="FAIL",
            failed_tickers=[],
            warnings=["No research_board_full JSON found — run scan-universe then export-research-board --latest"],
            recommended_next_fix="python3 main.py scan-universe custom --tickers AMD NVDA PLTR --fast && python3 main.py export-research-board --latest",
        )

    records = _dedupe_records_by_ticker(load_records_from_full_json(path))
    ticker_audits = [audit_ticker_record(r) for r in records]

    failed = [t.ticker for t in ticker_audits if t.execution_status == "FAIL"]
    warn_tickers = [t.ticker for t in ticker_audits if t.execution_status == "WARNING"]
    all_warnings: List[str] = []
    for t in ticker_audits:
        for w in t.warnings:
            all_warnings.append(f"{t.ticker}: {w}")
    if warn_tickers:
        all_warnings.append(f"WARNING tickers: {', '.join(warn_tickers)}")

    if not records:
        pipeline_status = "FAIL"
        next_fix = "Run scan-universe — watchlist is empty."
    elif failed:
        pipeline_status = "FAIL"
        next_fix = (
            f"Re-run scan for failed tickers ({', '.join(failed[:6])}) "
            "and verify analyst_reports in research_board_full JSON."
        )
    elif warn_tickers:
        pipeline_status = "WARNING"
        next_fix = "Review WARNING tickers — add manual source verification or Quartr notes."
    else:
        pipeline_status = "PASS"
        next_fix = "Pipeline complete — proceed to research-session and optional Notion sync."

    return AnalystExecutionAuditResult(
        json_path=str(path),
        source_path=str(path),
        total_tickers=len(ticker_audits),
        tickers=ticker_audits,
        analyst_pipeline_status=pipeline_status,
        failed_tickers=failed,
        warnings=all_warnings,
        recommended_next_fix=next_fix,
    )


def _redact(text: str) -> str:
    out = text
    for pattern in SECRET_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out


def format_audit_markdown(result: AnalystExecutionAuditResult) -> str:
    lines = [
        "# Analyst Execution Audit",
        "",
        f"**Source:** `{result.source_path or 'none'}`",
        f"**Tickers:** {result.total_tickers}",
        f"**Pipeline status:** {result.analyst_pipeline_status}",
        "",
        "## Per-ticker",
        "",
        "| Ticker | Status | Desks passed | Desks missing | Source conf | Final summary |",
        "|--------|--------|--------------|---------------|-------------|---------------|",
    ]
    for t in result.tickers:
        lines.append(
            f"| {t.ticker} | {t.execution_status} | {len(t.desks_passed)}/6 | "
            f"{', '.join(t.desks_missing) or '—'} | "
            f"{'yes' if t.source_confidence_present else 'no'} | "
            f"{'yes' if t.final_summary_present else 'no'} |"
        )

    if result.failed_tickers:
        lines.extend(["", "## Failed tickers", ""])
        for ticker in result.failed_tickers:
            audit = next((x for x in result.tickers if x.ticker == ticker), None)
            if audit:
                lines.append(f"- **{ticker}**: missing {', '.join(audit.missing_required_fields)}")

    if result.warnings:
        lines.extend(["", "## Warnings", ""])
        for w in result.warnings[:20]:
            lines.append(f"- {w}")

    lines.extend(
        [
            "",
            "## Recommended next fix",
            "",
            result.recommended_next_fix,
            "",
            "*Research-only audit — no trade instructions.*",
        ]
    )
    return _redact("\n".join(lines))


def format_audit_console(result: AnalystExecutionAuditResult) -> str:
    lines = [
        "",
        "ANALYST EXECUTION AUDIT",
        "=" * 50,
        f"Source: {result.source_path or 'none'}",
        f"Tickers: {result.total_tickers}",
        f"Pipeline status: {result.analyst_pipeline_status}",
        "",
    ]
    for t in result.tickers:
        mark = {"PASS": "✅", "WARNING": "⚠️", "FAIL": "❌"}.get(t.execution_status, "·")
        lines.append(
            f"  {mark} {t.ticker}: {t.execution_status} "
            f"(desks {len(t.desks_passed)}/6, source_conf={'yes' if t.source_confidence_present else 'no'})"
        )
    if result.failed_tickers:
        lines.append("")
        lines.append(f"Failed: {', '.join(result.failed_tickers)}")
    lines.append("")
    lines.append(f"Next fix: {result.recommended_next_fix}")
    return _redact("\n".join(lines))


def write_analyst_execution_audit(
    *,
    json_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> Tuple[str, str, AnalystExecutionAuditResult]:
    """Write markdown + JSON audit reports."""
    result = run_analyst_execution_audit(json_path=json_path)
    out = output_dir or (_repo_root() / "reports")
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    md_path = out / f"analyst_execution_audit_{ts}.md"
    json_out = out / f"analyst_execution_audit_{ts}.json"

    md_path.write_text(format_audit_markdown(result), encoding="utf-8")
    payload = result.to_dict()
    payload["report_paths"] = {"markdown": str(md_path), "json": str(json_out)}
    json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    result.json_path = str(json_out)
    return str(md_path), str(json_out), result
