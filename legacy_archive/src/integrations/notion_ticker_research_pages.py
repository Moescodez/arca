"""
Per-ticker Notion research dossier pages — analyst sections as toggles (research-only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    NotionSyncTarget,
    _create_notion_client,
    find_dashboard_page_for_ticker,
    load_notion_config,
    mask_database_id,
    resolve_notion_sync_target,
)
from src.integrations.notion_weekly_brief import find_existing_brief_page
from src.opportunity.research_board_export import (
    ensure_analyst_reports,
    find_latest_research_board_json,
    load_records_from_full_json,
    research_board_row,
)
from src.reports.source_handles import build_source_handles

TICKER_PAGES_PARENT_TITLE = "Ticker Research Pages"
SECTION_TITLES: Tuple[str, ...] = (
    "Evidence Summary",
    "Data Coverage Summary",
    "Multi-Source Evidence",
    "Executive Summary",
    "Analyst Consensus",
    "Fundamentals Analyst",
    "Fundamentals Analyst Evidence",
    "Technical Analyst",
    "Technical Analyst Evidence",
    "Catalyst Research Analyst",
    "Pattern / Backtest Evidence",
    "Backtest / Validation Analyst",
    "Options Realism Analyst",
    "Risk Analyst",
    "Data Intelligence / Sources",
    "Manual Review Checklist",
    "Fetch Gap Plan",
    "Decision / Outcome Log",
)

_FORBIDDEN_WORDS = ("buy now", "sell now", "take trade", "trade now")


@dataclass
class TickerPageResult:
    ticker: str
    dry_run: bool
    page_id: Optional[str] = None
    page_url: Optional[str] = None
    created: bool = False
    updated: bool = False
    analyst_tabs_status: str = "Pending"
    latest_audit_status: str = "Unknown"
    research_page_handle: Optional[str] = None
    message: str = ""
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "dry_run": self.dry_run,
            "page_id": self.page_id,
            "page_url": self.page_url,
            "created": self.created,
            "updated": self.updated,
            "analyst_tabs_status": self.analyst_tabs_status,
            "latest_audit_status": self.latest_audit_status,
            "research_page_handle": self.research_page_handle,
            "message": self.message,
            "errors": self.errors,
        }


@dataclass
class TickerPagesSyncResult:
    dry_run: bool
    source_json: Optional[str]
    total: int
    results: List[TickerPageResult]
    parent_page_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "source_json": self.source_json,
            "total": self.total,
            "parent_page_id": self.parent_page_id,
            "results": [r.to_dict() for r in self.results],
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _dashboard_page_id() -> str:
    import os

    from src.integrations.notion_dashboard_organizer import _load_dashboard_page_id

    return _load_dashboard_page_id() or os.getenv(
        "NOTION_DASHBOARD_PAGE_ID", "5b6f1271437f4a6fa498110c2bb36cb7"
    )


def _assert_research_language(text: str) -> None:
    lower = text.lower()
    for word in _FORBIDDEN_WORDS:
        if word in lower:
            raise ValueError(f"Research-only language required — found '{word}'")


def _flat(value: Any, *, max_len: int = 600) -> str:
    if value is None:
        return "—"
    if isinstance(value, (list, tuple)):
        text = "; ".join(str(v).strip() for v in value if v)
    else:
        text = str(value).strip()
    if not text:
        return "—"
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def _desk_section_lines(desk_name: str, desk: Dict[str, Any], export_row: Dict[str, str]) -> List[str]:
    prefix = {
        "fundamentals": ("fundamentals_label", "fundamentals_score", "top_fundamental_strengths", "top_fundamental_risks", "missing_fundamental_inputs"),
        "technical": ("technical_grade", "technical_score", "top_technical_strengths", "top_technical_risks", "missing_technical_inputs"),
        "catalyst_quartr": ("catalyst_label", "catalyst_score", "top_catalyst_strengths", "top_catalyst_risks", "missing_catalyst_inputs"),
        "backtest": ("backtest_edge_label", None, None, None, None),
        "options": ("options_label", None, None, None, None),
        "risk": ("risk_label", None, None, None, None),
    }
    mapping = prefix.get(desk_name, ())
    grade = _flat(desk.get(mapping[0]) if mapping else desk.get(f"{desk_name}_label") or export_row.get(mapping[0] if mapping else ""))
    score = _flat(desk.get(f"{desk_name}_score") or export_row.get(mapping[1] if len(mapping) > 1 and mapping[1] else ""))
    strengths = _flat(desk.get("top_fundamental_strengths") or desk.get("top_technical_strengths") or desk.get("top_catalyst_strengths") or export_row.get(mapping[2] if len(mapping) > 2 and mapping[2] else ""))
    risks = _flat(desk.get("top_fundamental_risks") or desk.get("top_technical_risks") or desk.get("top_catalyst_risks") or export_row.get(mapping[3] if len(mapping) > 3 and mapping[3] else ""))
    missing = _flat(desk.get("missing_fundamental_inputs") or desk.get("missing_technical_inputs") or desk.get("missing_catalyst_inputs") or export_row.get(mapping[4] if len(mapping) > 4 and mapping[4] else ""))
    summary = _flat(
        desk.get("fundamentals_summary")
        or desk.get("technical_summary")
        or desk.get("catalyst_summary")
        or desk.get("backtest_summary")
        or desk.get("options_summary")
        or desk.get("risk_summary")
    )
    conf = _flat(desk.get("confidence_explanation") or desk.get("fundamentals_confidence_explanation") or desk.get("technical_confidence_explanation"))
    questions = _flat(desk.get("manual_questions") or desk.get("questions"))

    return [
        f"**Desk grade/label:** {grade}",
        f"**Score:** {score}",
        f"**Strengths:** {strengths}",
        f"**Risks:** {risks}",
        f"**Missing data:** {missing}",
        f"**Source confidence:** {conf}",
        f"**Evidence summary:** {summary}",
        f"**Manual questions:** {questions}",
    ]


def _evidence_table_lines(rows: Optional[List[Dict[str, Any]]]) -> List[str]:
    if not rows:
        return ["_Missing data — not scored._"]
    lines = ["| Category | Score | Evidence | Missing | Warning |", "| --- | --- | --- | --- | --- |"]
    for row in rows[:13]:
        lines.append(
            "| {cat} | {score} | {evidence} | {missing} | {warning} |".format(
                cat=_flat(row.get("category"), max_len=40),
                score=_flat(row.get("score"), max_len=12),
                evidence=_flat(row.get("evidence"), max_len=120),
                missing="yes" if row.get("missing_data") else "no",
                warning=_flat(row.get("warning"), max_len=60),
            )
        )
    return lines


def _pattern_evidence_lines(rec: Dict[str, Any]) -> List[str]:
    from src.backtest.accuracy_lookup import AccuracyLookup
    from src.verification.pattern_logic_verification import verify_pattern_record

    lookup = AccuracyLookup.from_reports_dir("reports")
    pat = verify_pattern_record(rec, lookup=lookup)
    return [
        f"**Detected patterns:** {_flat(pat.get('detected_patterns'))}",
        f"**Primary pattern:** {_flat(pat.get('primary_pattern'))}",
        f"**Dependability:** {_flat(pat.get('pattern_dependability_label'))}",
        f"**Win rate / sample:** {_flat(pat.get('historical_win_rate'))} / {_flat(pat.get('historical_sample_size'))}",
        f"**False breakout rate:** {_flat(pat.get('false_breakout_rate'))}",
        f"**Pattern warning:** {_flat(pat.get('pattern_warning'))}",
    ]


def build_ticker_dossier_markdown(
    record: Dict[str, Any],
    *,
    handles: Optional[Dict[str, Any]] = None,
    audit_status: str = "Unknown",
) -> str:
    """Build readable dossier markdown — no huge raw JSON."""
    rec = ensure_analyst_reports(record)
    reports = rec.get("analyst_reports") or {}
    board = reports.get("research_board") or rec.get("research_board_summary") or {}
    category = rec.get("category") or (rec.get("categories") or ["Custom Watchlist"])[0]
    export_row = research_board_row(rec, str(category))
    ticker = str(rec.get("ticker") or "UNKNOWN").upper()
    handles_payload = handles or build_source_handles()
    handle_map = handles_payload.get("handles") or {}

    from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness
    from src.app.research_dashboard import compute_swing_thesis
    from src.data.data_coverage_audit import audit_ticker_coverage
    from src.data.fetch_gap_planner import build_fetch_gap_plan
    from src.data.source_agreement import agreement_from_record

    completeness = evaluate_evidence_completeness(rec)
    thesis = compute_swing_thesis(rec)
    coverage = audit_ticker_coverage(rec)
    agreement = agreement_from_record(rec)
    gap_plan = build_fetch_gap_plan(rec)[:8]
    fund_desk = reports.get("fundamentals") or {}
    tech_desk = reports.get("technical") or {}

    lines = [
        f"# {ticker} — Research Dossier",
        "",
        f"*Generated for manual research review · Audit status: {audit_status}*",
        "",
        "## Source handles",
        "",
    ]
    for key, path in handle_map.items():
        lines.append(f"- {key}: `{path or 'missing'}`")
    lines.append("")

    exec_lines = [
        f"**Classification:** {_flat(board.get('research_classification') or export_row.get('research_classification'))}",
        f"**Risk label:** {_flat(export_row.get('risk_label'))}",
        f"**Source confidence:** {_flat(export_row.get('source_confidence_score'))} ({_flat(export_row.get('source_agreement_status'))})",
        f"**Watch reason:** {_flat(export_row.get('watch_reason'))}",
        f"**Summary:** {_flat(board.get('final_research_summary') or export_row.get('final_research_summary'))}",
    ]

    section_content: Dict[str, List[str]] = {
        "Evidence Summary": [
            f"**Swing thesis:** {_flat(thesis.get('thesis_grade'))} (score {_flat(thesis.get('thesis_score'))})",
            f"**Evidence completeness:** {_flat(completeness.get('evidence_completeness_label'))} ({_flat(completeness.get('evidence_completeness_score'))})",
            f"**High conviction allowed:** {'yes' if completeness.get('high_conviction_allowed') else 'no'}",
            f"**Manual review required:** {'yes' if completeness.get('manual_review_required') else 'no'}",
            f"**Evidence issues:** {_flat(completeness.get('evidence_issues'))}",
        ],
        "Data Coverage Summary": [
            f"**Overall coverage:** {_flat(coverage.get('data_coverage_label'))} ({_flat(coverage.get('data_coverage_score'))})",
            f"**Manual research needed:** {'yes' if coverage.get('manual_research_needed') else 'no'}",
        ] + [
            f"- **{desk}:** {info.get('coverage_label')} — missing {len(info.get('missing_fields') or [])} fields"
            for desk, info in (coverage.get("desks") or {}).items()
        ],
        "Multi-Source Evidence": [
            f"**Source agreement:** {_flat(agreement.get('source_agreement_status'))}",
            f"**Source confidence score:** {_flat(agreement.get('source_confidence_score'))}",
            f"**Critical single-source fields:** {_flat(agreement.get('critical_single_source_fields'))}",
            f"**Conflicting fields:** {_flat(agreement.get('conflicting_fields'))}",
        ],
        "Executive Summary": exec_lines,
        "Analyst Consensus": [
            f"**Consensus:** {_flat(board.get('analyst_consensus') or export_row.get('analyst_consensus'))}",
            f"**Key strengths:** {_flat(board.get('key_strengths') or export_row.get('key_strengths'))}",
            f"**Key risks:** {_flat(board.get('key_risks') or export_row.get('key_risks'))}",
            f"**Confirmation needed:** {_flat(board.get('confirmation_needed') or export_row.get('confirmation_needed'))}",
        ],
        "Fundamentals Analyst": _desk_section_lines("fundamentals", reports.get("fundamentals") or {}, export_row),
        "Fundamentals Analyst Evidence": _evidence_table_lines(fund_desk.get("fundamentals_evidence")),
        "Technical Analyst": _desk_section_lines("technical", reports.get("technical") or {}, export_row),
        "Technical Analyst Evidence": _evidence_table_lines(tech_desk.get("technical_evidence")),
        "Catalyst Research Analyst": _desk_section_lines("catalyst_quartr", reports.get("catalyst_quartr") or {}, export_row),
        "Pattern / Backtest Evidence": _pattern_evidence_lines(rec),
        "Backtest / Validation Analyst": _desk_section_lines("backtest", reports.get("backtest") or {}, export_row),
        "Options Realism Analyst": _desk_section_lines("options", reports.get("options") or {}, export_row),
        "Risk Analyst": _desk_section_lines("risk", reports.get("risk") or {}, export_row),
        "Data Intelligence / Sources": [
            f"**Source confidence score:** {_flat(export_row.get('source_confidence_score'))}",
            f"**Agreement status:** {_flat(export_row.get('source_agreement_status'))}",
            f"**OHLCV source:** {_flat(export_row.get('ohlcv_source'))}",
            f"**Price source:** {_flat(export_row.get('price_source'))}",
            f"**Cache used:** {_flat(export_row.get('cache_used'))}",
            f"**Manual verification needed:** {_flat(export_row.get('manual_verification_needed'))}",
        ],
        "Manual Review Checklist": [
            f"- [ ] {_flat(export_row.get('questions_to_answer_before_deciding'))}",
            f"- [ ] {_flat(export_row.get('next_manual_check'))}",
            f"- [ ] Priority: {_flat(export_row.get('manual_review_priority'))}",
        ],
        "Fetch Gap Plan": [
            f"- {p.get('missing_field')}: {p.get('command_or_manual_action')}"
            for p in gap_plan
        ] or ["No fetch gaps flagged."],
        "Decision / Outcome Log": [
            "*Log manual research outcomes via `python3 main.py log-outcome TICKER \"notes\"`*",
            "",
            f"**Status:** {_flat(export_row.get('status'))}",
        ],
    }

    for title in SECTION_TITLES:
        lines.append(f"## {title}")
        lines.append("")
        for row in section_content.get(title, ["—"]):
            lines.append(row)
        lines.append("")

    body = "\n".join(lines)
    _assert_research_language(body)
    if len(body) > 90000:
        body = body[:89900] + "\n\n…(truncated for Notion readability)"
    return body


def _resolve_ticker_pages_parent(client: Any, dashboard_id: str, *, dry_run: bool) -> Optional[str]:
    existing = find_existing_brief_page(client, dashboard_id, TICKER_PAGES_PARENT_TITLE)
    if existing:
        return existing
    if dry_run:
        return None
    created = client.pages.create(
        parent={"type": "page_id", "page_id": dashboard_id},
        properties={
            "title": {
                "title": [{"type": "text", "text": {"content": TICKER_PAGES_PARENT_TITLE}}]
            }
        },
    )
    return created.get("id")


def _find_ticker_page(client: Any, parent_id: str, ticker: str) -> Optional[str]:
    title = f"{ticker} — Research Dossier"
    return find_existing_brief_page(client, parent_id, title)


def _audit_status_for_ticker(ticker: str) -> str:
    try:
        from src.analyst.analyst_execution_audit import run_analyst_execution_audit

        audit = run_analyst_execution_audit()
        for t in audit.tickers:
            if t.ticker == ticker:
                return t.execution_status
    except Exception:
        pass
    return "Unknown"


def sync_ticker_research_pages(
    *,
    json_path: Optional[Path] = None,
    dry_run: bool = True,
    limit: Optional[int] = None,
) -> TickerPagesSyncResult:
    path = json_path or find_latest_research_board_json()
    if not path or not path.exists():
        return TickerPagesSyncResult(
            dry_run=dry_run,
            source_json=None,
            total=0,
            results=[],
        )

    records = load_records_from_full_json(path)
    seen: set[str] = set()
    unique: List[Dict[str, Any]] = []
    for rec in records:
        ticker = str(rec.get("ticker") or "").upper()
        if ticker and ticker not in seen:
            seen.add(ticker)
            unique.append(rec)
    if limit:
        unique = unique[:limit]

    handles = build_source_handles()
    results: List[TickerPageResult] = []
    parent_id: Optional[str] = None

    client = None
    target: Optional[NotionSyncTarget] = None
    if not dry_run:
        try:
            api_key, db_id = load_notion_config()
            client = _create_notion_client(api_key)
            target = resolve_notion_sync_target(client, db_id)
            parent_id = _resolve_ticker_pages_parent(client, _dashboard_page_id(), dry_run=False)
        except NotionSyncConfigError as exc:
            for rec in unique:
                results.append(
                    TickerPageResult(
                        ticker=str(rec.get("ticker") or "").upper(),
                        dry_run=dry_run,
                        message=str(exc),
                    )
                )
            return TickerPagesSyncResult(
                dry_run=dry_run,
                source_json=str(path),
                total=len(results),
                results=results,
            )

    for rec in unique:
        ticker = str(rec.get("ticker") or "").upper()
        audit_status = _audit_status_for_ticker(ticker)
        markdown = build_ticker_dossier_markdown(rec, handles=handles, audit_status=audit_status)
        page_result = TickerPageResult(
            ticker=ticker,
            dry_run=dry_run,
            latest_audit_status=audit_status,
            analyst_tabs_status="Ready" if audit_status == "PASS" else "Needs Review",
        )

        if dry_run:
            page_result.message = f"Would create/update dossier ({len(markdown)} chars)"
            page_result.research_page_handle = f"notion://{ticker}-dossier-dry-run"
            results.append(page_result)
            continue

        assert client is not None
        assert parent_id is not None
        page_title = f"{ticker} — Research Dossier"
        existing = _find_ticker_page(client, parent_id, ticker)
        try:
            if existing:
                try:
                    client.pages.update(page_id=existing, markdown=markdown)
                except (TypeError, AttributeError):
                    from src.integrations.notion_agent_handoff import (
                        _append_markdown_body,
                        _clear_page_blocks,
                    )

                    _clear_page_blocks(client, existing)
                    _append_markdown_body(client, existing, markdown)
                page_result.page_id = existing
                page_result.updated = True
                page_result.message = "Dossier updated"
            else:
                created = client.pages.create(
                    parent={"type": "page_id", "page_id": parent_id},
                    icon={"type": "emoji", "emoji": "📁"},
                    properties={
                        "title": {
                            "title": [{"type": "text", "text": {"content": page_title[:200]}}]
                        }
                    },
                    markdown=markdown,
                )
                page_result.page_id = created.get("id")
                page_result.created = True
                page_result.message = "Dossier created"

            if page_result.page_id:
                page_result.page_url = f"https://www.notion.so/{page_result.page_id.replace('-', '')}"
                page_result.research_page_handle = page_result.page_url
                _update_database_row_handle(
                    client,
                    target,
                    ticker=ticker,
                    handle=page_result.research_page_handle,
                    audit_status=audit_status,
                    tabs_status=page_result.analyst_tabs_status,
                    generated_at=research_board_row(rec, str(rec.get("category") or "Custom Watchlist")).get(
                        "generated_at", ""
                    ),
                )
        except Exception as exc:
            page_result.message = f"Failed: {exc}"
            page_result.errors.append(str(exc))

        results.append(page_result)

    return TickerPagesSyncResult(
        dry_run=dry_run,
        source_json=str(path),
        total=len(results),
        results=results,
        parent_page_id=parent_id,
    )


def _update_database_row_handle(
    client: Any,
    target: Optional[NotionSyncTarget],
    *,
    ticker: str,
    handle: str,
    audit_status: str,
    tabs_status: str,
    generated_at: str,
) -> None:
    """Best-effort update of dashboard row operational fields."""
    if not target:
        return

    page_id = find_dashboard_page_for_ticker(client, target, ticker=ticker)
    if not page_id:
        return

    try:
        props: Dict[str, Any] = {}
        if handle:
            props["research_page_handle"] = {
                "rich_text": [{"type": "text", "text": {"content": handle[:2000]}}]
            }
        if audit_status:
            props["latest_audit_status"] = {"select": {"name": audit_status[:100]}}
        if tabs_status:
            props["analyst_tabs_status"] = {"select": {"name": tabs_status[:100]}}
        if props:
            client.pages.update(page_id=page_id, properties=props)
    except Exception:
        pass


def format_ticker_pages_console(result: TickerPagesSyncResult) -> str:
    lines = [
        "",
        "TICKER RESEARCH PAGES SYNC",
        "=" * 50,
        f"Mode: {'DRY RUN' if result.dry_run else 'LIVE'}",
        f"Source JSON: {result.source_path if hasattr(result, 'source_path') else result.source_json}",
        f"Tickers: {result.total}",
    ]
    for item in result.results:
        mark = "✅" if not item.errors else "❌"
        lines.append(
            f"  {mark} {item.ticker}: {item.message} "
            f"(audit={item.latest_audit_status}, tabs={item.analyst_tabs_status})"
        )
    return "\n".join(lines)
