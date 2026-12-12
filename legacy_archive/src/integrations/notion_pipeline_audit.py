"""
Notion pipeline audit — CSV fill rates, trusted-source attribution, view readiness.

Reads latest (or given) research_board_export CSV; does not call Notion unless --schema.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.integrations.notion_sync_schema import (
    NOTION_OPERATING_VIEWS,
    NOTION_SYNC_DATABASE_SCHEMA,
    REQUIRED_SYNC_PROPERTIES,
)
from src.opportunity.research_board_export import RESEARCH_BOARD_EXPORT_COLUMNS

# Pipeline stage → trusted source registry (research-only; no invented data).
FIELD_PIPELINE: Dict[str, Dict[str, str]] = {
    "ticker": {"stage": "scan", "source": "universe_config"},
    "generated_at": {"stage": "export", "source": "computed_export_timestamp"},
    "universe": {"stage": "scan", "source": "opportunity_universe"},
    "category": {"stage": "scan", "source": "category_mapping"},
    "sector": {"stage": "scan", "source": "universe_metadata"},
    "theme": {"stage": "scan", "source": "category_mapping"},
    "status": {"stage": "export", "source": "computed_notion_sync_status"},
    "manual_review_priority": {"stage": "rank_opportunities", "source": "watch_reason_tracker"},
    "watch_reason": {"stage": "rank_opportunities", "source": "watch_reason_tracker"},
    "research_classification": {"stage": "rank_opportunities", "source": "analyst_reports"},
    "analyst_consensus": {"stage": "rank_opportunities", "source": "analyst_reports"},
    "key_strengths": {"stage": "rank_opportunities", "source": "research_board"},
    "key_risks": {"stage": "rank_opportunities", "source": "research_board"},
    "confirmation_needed": {"stage": "rank_opportunities", "source": "research_board"},
    "questions_to_answer_before_deciding": {"stage": "rank_opportunities", "source": "research_board"},
    "final_research_summary": {"stage": "rank_opportunities", "source": "research_board"},
    "fundamentals_label": {"stage": "rank_opportunities", "source": "yahoo_finance|sec_edgar|etf_na"},
    "fundamentals_score": {"stage": "rank_opportunities", "source": "yahoo_finance|sec_edgar|etf_na"},
    "top_fundamental_strengths": {"stage": "rank_opportunities", "source": "fundamentals_analyst"},
    "top_fundamental_risks": {"stage": "rank_opportunities", "source": "fundamentals_analyst"},
    "missing_fundamental_inputs": {"stage": "rank_opportunities", "source": "fundamentals_analyst"},
    "technical_grade": {"stage": "rank_opportunities", "source": "technical_analyst|ohlcv"},
    "technical_score": {"stage": "rank_opportunities", "source": "technical_analyst|ohlcv"},
    "technical_bias": {"stage": "rank_opportunities", "source": "technical_analyst"},
    "top_technical_strengths": {"stage": "rank_opportunities", "source": "technical_analyst"},
    "top_technical_risks": {"stage": "rank_opportunities", "source": "technical_analyst"},
    "missing_technical_inputs": {"stage": "rank_opportunities", "source": "technical_analyst"},
    "catalyst_label": {"stage": "rank_opportunities", "source": "catalyst_quartr|sec_edgar|finnhub"},
    "catalyst_score": {"stage": "rank_opportunities", "source": "catalyst_quartr|sec_edgar|finnhub"},
    "move_driver": {"stage": "rank_opportunities", "source": "move_attribution|catalyst_quartr"},
    "top_catalyst_strengths": {"stage": "rank_opportunities", "source": "catalyst_quartr_analyst"},
    "top_catalyst_risks": {"stage": "rank_opportunities", "source": "catalyst_quartr_analyst"},
    "missing_catalyst_inputs": {"stage": "rank_opportunities", "source": "catalyst_quartr_analyst"},
    "backtest_edge_label": {"stage": "rank_opportunities", "source": "backtest_validation"},
    "options_label": {"stage": "rank_opportunities", "source": "options_scoring"},
    "risk_label": {"stage": "scan", "source": "risk_plan_gate"},
    "source_confidence_score": {"stage": "scan", "source": "multi_source_market_data"},
    "source_agreement_status": {"stage": "scan", "source": "multi_source_market_data"},
    "research_page_handle": {"stage": "notion_pages", "source": "sync_ticker_research_pages"},
    "analyst_tabs_status": {"stage": "notion_pages", "source": "sync_ticker_research_pages"},
    "latest_audit_status": {"stage": "analyst_audit", "source": "analyst_execution_audit"},
}

# Export-only columns (not synced to Notion but validated on export).
EXPORT_ONLY_FIELDS: Tuple[str, ...] = tuple(
    c for c in RESEARCH_BOARD_EXPORT_COLUMNS if c not in NOTION_SYNC_DATABASE_SCHEMA
)

CORE_EQUITY_ANALYST_FIELDS: Tuple[str, ...] = (
    "research_classification",
    "analyst_consensus",
    "risk_label",
    "source_confidence_score",
    "source_agreement_status",
    "manual_review_priority",
    "status",
)

VIEW_REQUIRED_FIELDS: Dict[str, Tuple[str, ...]] = {
    "Daily Review": (
        "ticker",
        "generated_at",
        "research_classification",
        "analyst_consensus",
        "risk_label",
        "source_confidence_score",
        "source_agreement_status",
        "manual_review_priority",
        "watch_reason",
        "status",
    ),
    "High Priority": ("ticker", "manual_review_priority"),
    "Risk Problems": ("ticker", "risk_label"),
    "Data Confidence Issues": ("ticker", "source_agreement_status"),
    "Needs Confirmation": ("ticker", "research_classification"),
    "Avoid / Poor Evidence": ("ticker", "research_classification"),
    "By Classification": ("ticker", "research_classification"),
    "Weekly Review": ("ticker", "generated_at", "universe", "category"),
    "Analyst Audit Warnings": ("ticker", "manual_review_priority"),
}

EQUITY_CORE_FILL_THRESHOLD = 0.80
NOTION_SYNC_FILL_THRESHOLD = 0.95
OPTIONAL_NOTION_FILL_THRESHOLD = 0.50
OPTIONAL_NOTION_FIELDS: Tuple[str, ...] = (
    "theme",
    "top_catalyst_strengths",
    "top_fundamental_strengths",
)
POST_SYNC_NOTION_FIELDS: Tuple[str, ...] = (
    "research_page_handle",
    "analyst_tabs_status",
    "latest_audit_status",
)
EQUITY_ONLY_NOTION_FIELDS: Tuple[str, ...] = ()
ETF_FOUNDATION_LABEL = "ETF / Foundation N/A"


@dataclass
class ColumnAudit:
    column: str
    fill_rate: float
    filled_rows: int
    total_rows: int
    pipeline_stage: str
    trusted_source: str
    synced_to_notion: bool
    issues: List[str] = field(default_factory=list)


@dataclass
class PipelineAuditResult:
    csv_path: Optional[str]
    total_rows: int
    unique_tickers: int
    equity_rows: int
    etf_rows: int
    columns: List[ColumnAudit]
    view_readiness: Dict[str, str]
    notion_schema_gaps: List[str]
    export_only_summary: List[str]
    failures: List[str]
    warnings: List[str]
    passed: bool

    @property
    def zero_fill_notion_properties(self) -> List[str]:
        return list(self.notion_schema_gaps)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "csv_path": self.csv_path,
            "total_rows": self.total_rows,
            "unique_tickers": self.unique_tickers,
            "equity_rows": self.equity_rows,
            "etf_rows": self.etf_rows,
            "passed": self.passed,
            "failures": self.failures,
            "warnings": self.warnings,
            "notion_schema_gaps": self.notion_schema_gaps,
            "view_readiness": self.view_readiness,
            "columns": [
                {
                    "column": c.column,
                    "fill_rate": c.fill_rate,
                    "pipeline_stage": c.pipeline_stage,
                    "trusted_source": c.trusted_source,
                    "synced_to_notion": c.synced_to_notion,
                    "issues": c.issues,
                }
                for c in self.columns
            ],
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _is_filled(value: Any) -> bool:
    return bool(str(value or "").strip())


def _is_etf_row(row: Dict[str, str]) -> bool:
    label = str(row.get("fundamentals_label") or "")
    category = str(row.get("category") or "")
    theme = str(row.get("theme") or "")
    if ETF_FOUNDATION_LABEL in label:
        return True
    combined = f"{category} {theme}".upper()
    return "ETF" in combined or "LEVERAGED" in combined


def load_csv_rows(csv_path: Path) -> List[Dict[str, str]]:
    with open(csv_path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def find_latest_export_csv(reports_dir: Optional[Path] = None) -> Optional[Path]:
    from src.integrations.notion_research_board_sync import find_latest_research_board_csv

    return find_latest_research_board_csv(reports_dir)


def audit_column(
    column: str,
    rows: Sequence[Dict[str, str]],
    *,
    synced_to_notion: bool,
) -> ColumnAudit:
    total = len(rows)
    filled = sum(1 for r in rows if _is_filled(r.get(column)))
    meta = FIELD_PIPELINE.get(column, {"stage": "unknown", "source": "unknown"})
    rate = (filled / total) if total else 0.0
    issues: List[str] = []
    if (
        synced_to_notion
        and rate == 0
        and column in REQUIRED_SYNC_PROPERTIES
        and column not in POST_SYNC_NOTION_FIELDS
    ):
        issues.append("Notion property never populated from export")
    if column == "manual_review_priority" and rows:
        bad_case = sum(
            1
            for r in rows
            if _is_filled(r.get(column))
            and str(r.get(column)).strip() not in ("High", "Medium-High", "Medium", "Low")
        )
        if bad_case:
            issues.append(f"{bad_case} rows use non-Notion priority labels")
    return ColumnAudit(
        column=column,
        fill_rate=round(rate, 4),
        filled_rows=filled,
        total_rows=total,
        pipeline_stage=meta["stage"],
        trusted_source=meta["source"],
        synced_to_notion=synced_to_notion,
        issues=issues,
    )


def _field_fill_rate(column: str, rows: Sequence[Dict[str, str]], equity_rows: Sequence[Dict[str, str]]) -> float:
    if column in EQUITY_ONLY_NOTION_FIELDS and equity_rows:
        filled = sum(1 for r in equity_rows if _is_filled(r.get(column)))
        return filled / len(equity_rows)
    total = len(rows)
    if not total:
        return 0.0
    filled = sum(1 for r in rows if _is_filled(r.get(column)))
    return filled / total


def _equity_core_fill_rate(rows: Sequence[Dict[str, str]], equity_rows: Sequence[Dict[str, str]]) -> float:
    if not equity_rows:
        return 1.0
    scores: List[float] = []
    for field in CORE_EQUITY_ANALYST_FIELDS:
        scores.append(_field_fill_rate(field, rows, equity_rows))
    return sum(scores) / len(scores) if scores else 0.0


def _assess_view_readiness(columns: Dict[str, ColumnAudit]) -> Dict[str, str]:
    readiness: Dict[str, str] = {}
    for view_name, required in VIEW_REQUIRED_FIELDS.items():
        missing = [f for f in required if columns.get(f) and columns[f].fill_rate == 0]
        if missing:
            readiness[view_name] = f"GAP — unfilled: {', '.join(missing)}"
        elif any(columns.get(f) and columns[f].issues for f in required):
            bad = [f for f in required if columns.get(f) and columns[f].issues]
            readiness[view_name] = f"WARN — check {', '.join(bad)}"
        else:
            readiness[view_name] = "OK"
    return readiness


def run_notion_pipeline_audit(
    csv_path: Optional[Path] = None,
    *,
    equity_core_threshold: float = EQUITY_CORE_FILL_THRESHOLD,
    notion_sync_threshold: float = NOTION_SYNC_FILL_THRESHOLD,
) -> PipelineAuditResult:
    path = csv_path or find_latest_export_csv()
    if not path or not path.exists():
        return PipelineAuditResult(
            csv_path=str(path) if path else None,
            total_rows=0,
            unique_tickers=0,
            equity_rows=0,
            etf_rows=0,
            columns=[],
            view_readiness={},
            notion_schema_gaps=list(REQUIRED_SYNC_PROPERTIES),
            export_only_summary=[],
            failures=["No research_board_export CSV found — run scan then export-research-board --latest"],
            warnings=[],
            passed=False,
        )

    rows = load_csv_rows(path)
    tickers = {str(r.get("ticker") or "").upper() for r in rows if r.get("ticker")}
    etf_rows = [r for r in rows if _is_etf_row(r)]
    equity_rows = [r for r in rows if not _is_etf_row(r)]

    all_columns = list(dict.fromkeys(list(RESEARCH_BOARD_EXPORT_COLUMNS) + list(REQUIRED_SYNC_PROPERTIES)))
    column_audits: List[ColumnAudit] = []
    column_map: Dict[str, ColumnAudit] = {}
    for col in all_columns:
        audit = audit_column(
            col,
            rows,
            synced_to_notion=col in NOTION_SYNC_DATABASE_SCHEMA,
        )
        column_audits.append(audit)
        column_map[col] = audit

    notion_gaps = [
        prop
        for prop in REQUIRED_SYNC_PROPERTIES
        if prop not in {c.column for c in column_audits}
        or column_map.get(prop, ColumnAudit(prop, 0, 0, 0, "", "", False)).fill_rate == 0
    ]

    failures: List[str] = []
    warnings: List[str] = []

    for prop in REQUIRED_SYNC_PROPERTIES:
        if prop in POST_SYNC_NOTION_FIELDS:
            continue
        audit = column_map.get(prop)
        threshold = (
            OPTIONAL_NOTION_FILL_THRESHOLD
            if prop in OPTIONAL_NOTION_FIELDS
            else notion_sync_threshold
        )
        effective_rate = _field_fill_rate(prop, rows, equity_rows)
        if not audit:
            failures.append(f"Notion property `{prop}` missing from export columns")
        elif effective_rate < threshold:
            scope = "equity rows" if prop in EQUITY_ONLY_NOTION_FIELDS else "all rows"
            failures.append(
                f"Notion sync field `{prop}` fill {effective_rate:.0%} on {scope} "
                f"(need ≥{threshold:.0%}) — source: {audit.trusted_source}"
            )
        elif prop in OPTIONAL_NOTION_FIELDS and effective_rate < notion_sync_threshold:
            warnings.append(
                f"Optional Notion field `{prop}` fill {effective_rate:.0%} "
                f"(target ≥{notion_sync_threshold:.0%})"
            )

    equity_core = _equity_core_fill_rate(rows, equity_rows)
    if equity_rows and equity_core < equity_core_threshold:
        failures.append(
            f"Equity core analyst fields avg fill {equity_core:.0%} "
            f"(need ≥{equity_core_threshold:.0%} on {len(equity_rows)} equity rows)"
        )

    for view, status in _assess_view_readiness(column_map).items():
        if status.startswith("GAP"):
            failures.append(f"Notion view `{view}`: {status}")

    for audit in column_audits:
        for issue in audit.issues:
            warnings.append(f"{audit.column}: {issue}")

    export_only = [
        f"{c.column} ({c.fill_rate:.0%}) — {c.trusted_source or 'export metadata'}"
        for c in column_audits
        if c.column in EXPORT_ONLY_FIELDS
    ]

    return PipelineAuditResult(
        csv_path=str(path),
        total_rows=len(rows),
        unique_tickers=len(tickers),
        equity_rows=len(equity_rows),
        etf_rows=len(etf_rows),
        columns=sorted(column_audits, key=lambda c: c.column),
        view_readiness=_assess_view_readiness(column_map),
        notion_schema_gaps=notion_gaps,
        export_only_summary=export_only,
        failures=failures,
        warnings=warnings,
        passed=not failures,
    )


def audit_research_board_csv(csv_path: Path) -> PipelineAuditResult:
    """Audit one export CSV path."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Research Board CSV not found: {path}")
    return run_notion_pipeline_audit(path)


def audit_latest_research_board_csv() -> PipelineAuditResult:
    """Audit the newest reports/research_board_export_*.csv."""
    path = find_latest_export_csv()
    if not path:
        raise FileNotFoundError(
            "No research_board_export CSV found. Run scan-universe then export-research-board --latest."
        )
    return run_notion_pipeline_audit(path)


def format_pipeline_audit_console(result: PipelineAuditResult, *, verbose: bool = False) -> str:
    lines = [
        "",
        "NOTION PIPELINE AUDIT",
        "=" * 60,
        f"CSV: {result.csv_path or 'none'}",
        f"Rows: {result.total_rows} | Tickers: {result.unique_tickers} | "
        f"Equity rows: {result.equity_rows} | ETF rows: {result.etf_rows}",
        f"Verdict: {'PASS' if result.passed else 'FAIL'}",
        "",
        "Per-column fill (Notion-synced first):",
        "column | fill | stage | source | notion",
        "-" * 60,
    ]
    synced = [c for c in result.columns if c.synced_to_notion]
    export_only = [c for c in result.columns if not c.synced_to_notion]
    for audit in synced:
        flag = " !" if audit.issues or audit.fill_rate < NOTION_SYNC_FILL_THRESHOLD else ""
        lines.append(
            f"{audit.column} | {audit.fill_rate:.0%} | {audit.pipeline_stage} | "
            f"{audit.trusted_source} | yes{flag}"
        )
    if verbose and export_only:
        lines.append("")
        lines.append("Export-only columns (not synced to Notion):")
        for audit in export_only:
            lines.append(f"  · {audit.column}: {audit.fill_rate:.0%}")

    lines.append("")
    lines.append("Notion operating views:")
    for view in NOTION_OPERATING_VIEWS:
        name = view["name"]
        lines.append(f"  · {name}: {result.view_readiness.get(name, 'n/a')}")

    if result.notion_schema_gaps:
        lines.append("")
        lines.append(f"Notion schema 0% fill: {', '.join(result.notion_schema_gaps)}")

    if result.warnings:
        lines.append("")
        lines.append("Warnings:")
        for w in result.warnings[:8]:
            lines.append(f"  · {w}")

    if result.failures:
        lines.append("")
        lines.append("Failures:")
        for f in result.failures:
            lines.append(f"  · {f}")

    lines.append("")
    lines.append(
        "Manual inputs still required: Quartr notes CSV (import-quartr-notes), "
        "TradingView document review (document-status), optional news APIs."
    )
    lines.append(
        "Full batch + validation: python3 main.py scan-universe custom --tickers AAPL AMD "
        "&& python3 main.py notion-pipeline-audit --latest"
    )
    return "\n".join(lines)
