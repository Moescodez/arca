"""Shared helpers for VERIFY1 verification commands."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def resolve_records(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
    top: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    from src.opportunity.research_board_export import (
        ensure_analyst_reports,
        find_latest_research_board_json,
        load_records_from_full_json,
    )

    if ticker:
        t = ticker.upper().strip()
        path = find_latest_research_board_json()
        if not path:
            return [], None
        records = load_records_from_full_json(path)
        match = next((r for r in records if str(r.get("ticker", "")).upper() == t), None)
        if not match:
            return [], str(path)
        from src.data.datafill.enrichment_bridge import enrich_record_from_datafill

        return [enrich_record_from_datafill(ensure_analyst_reports(dict(match)))], str(path)

    if latest:
        path = find_latest_research_board_json()
        if not path:
            return [], None
        records = [ensure_analyst_reports(dict(r)) for r in load_records_from_full_json(path)]
        if top is not None and top > 0:
            records = records[:top]
        from src.data.datafill.enrichment_bridge import enrich_records_if_needed

        return enrich_records_if_needed(records), str(path)

    return [], None


def aggregate_verdict(checks: Dict[str, bool], *, warnings: Optional[List[str]] = None) -> str:
    warnings = warnings or []
    if not checks:
        return "FAIL"
    if all(checks.values()) and not warnings:
        return "PASS"
    if any(not v for k, v in checks.items() if k.endswith("_required") or k in (
        "categories_present",
        "weights_total_100",
        "evidence_rows_complete",
        "required_fields_present",
        "grade_derivation_ok",
        "not_placeholder_only",
    )):
        return "FAIL"
    if any(not v for v in checks.values()) or warnings:
        return "WARNING"
    return "PASS"


def write_verification_artifacts(
    prefix: str,
    payload: Dict[str, Any],
) -> Tuple[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"{prefix}_{ts}.json"
    md_path = REPORTS / f"{prefix}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_verification_markdown(payload), encoding="utf-8")
    payload["report_paths"] = {"json": str(json_path), "markdown": str(md_path)}
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return str(md_path), str(json_path)


def format_verification_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        f"# {payload.get('title', 'Verification Report')}",
        "",
        f"**Generated:** {payload.get('generated_at', 'n/a')}",
        f"**Verdict:** {payload.get('verdict', 'n/a')}",
        f"**Source:** {payload.get('source_path', 'n/a')}",
        "",
    ]
    if payload.get("summary"):
        lines.extend(["## Summary", "", str(payload["summary"]), ""])
    checks = payload.get("checks") or {}
    if checks:
        lines.extend(["## Checks", ""])
        for key, ok in checks.items():
            mark = "PASS" if ok else "FAIL"
            lines.append(f"- {key}: {mark}")
        lines.append("")
    warnings = payload.get("warnings") or []
    if warnings:
        lines.extend(["## Warnings", ""])
        for w in warnings:
            lines.append(f"- {w}")
        lines.append("")
    for block in payload.get("sections") or []:
        lines.extend([f"## {block.get('title', 'Section')}", ""])
        if block.get("body"):
            lines.append(str(block["body"]))
            lines.append("")
        for row in block.get("rows") or []:
            if isinstance(row, dict):
                lines.append(
                    "| " + " | ".join(str(row.get(k, "")) for k in block.get("columns", row.keys())) + " |"
                )
        lines.append("")
    tickers = payload.get("tickers") or []
    if tickers and not (payload.get("sections")):
        for item in tickers[:20]:
            lines.append(f"### {item.get('ticker', '?')} — {item.get('verdict', 'n/a')}")
            if item.get("summary"):
                lines.append(str(item["summary"]))
            lines.append("")
    return "\n".join(lines)
