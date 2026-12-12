"""
PD1E — Per-ticker research dossier builder (local + Notion-ready markdown).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.integrations.notion_ticker_research_pages import build_ticker_dossier_markdown
from src.opportunity.research_board_export import (
    ensure_analyst_reports,
    find_latest_research_board_json,
    load_records_from_full_json,
)
from src.opportunity.target_projection import build_target_projection
from src.reports.source_handles import build_source_handles

MISSING_SECTION = "Missing data — manual review required."
DOSSIER_DIR = "research_dossiers"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def build_enhanced_dossier_markdown(
    record: Dict[str, Any],
    *,
    handles: Optional[Dict[str, Any]] = None,
    top5_row: Optional[Dict[str, Any]] = None,
) -> str:
    """Extend base dossier with price/target/invalidation section."""
    rec = ensure_analyst_reports(record)
    projection = build_target_projection(rec)
    base = build_ticker_dossier_markdown(rec, handles=handles)

    price_section = [
        "## Price / Target / Invalidation",
        "",
        f"- Current price: {projection.get('current_price') or MISSING_SECTION}",
        f"- Estimated target: {projection.get('target_price') or MISSING_SECTION} "
        f"({projection.get('target_source', 'missing')})",
        f"- Conservative target: {projection.get('conservative_target') or '—'}",
        f"- Invalidation: {projection.get('invalidation_price') or MISSING_SECTION}",
        f"- Distance to target: {projection.get('distance_to_target_pct') or '—'}%",
        f"- Estimated R/R: {projection.get('estimated_RR') or '—'}",
        f"- Projection confidence: {projection.get('projection_confidence') or '—'}",
        f"- Warning: {projection.get('projection_warning') or '—'}",
        "",
    ]
    if top5_row:
        price_section.extend([
            f"- Rank: {top5_row.get('rank', '—')}",
            f"- Why ranked: {top5_row.get('why_ranked', '—')}",
            f"- What would invalidate: {top5_row.get('what_would_invalidate', '—')}",
            "",
        ])

    # Insert after title block
    lines = base.split("\n")
    insert_at = 0
    for i, line in enumerate(lines):
        if line.startswith("## Executive Summary"):
            insert_at = i
            break
    if insert_at:
        return "\n".join(lines[:insert_at] + price_section + lines[insert_at:])
    return base + "\n" + "\n".join(price_section)


def build_research_dossiers(
    records: Sequence[Dict[str, Any]],
    *,
    limit: Optional[int] = None,
    dry_run: bool = True,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    handles_payload = build_source_handles()
    handles_payload["handles"]["@Top5Dashboard"] = handles_payload["handles"].get("@Top5Dashboard")
    out_base = output_dir or (_repo_root() / "reports" / DOSSIER_DIR)
    if not dry_run:
        out_base.mkdir(parents=True, exist_ok=True)

    results: List[Dict[str, Any]] = []
    seen: set = set()
    for rec in records:
        ticker = str(rec.get("ticker") or "").upper()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        md = build_enhanced_dossier_markdown(rec, handles=handles_payload)
        entry: Dict[str, Any] = {
            "ticker": ticker,
            "dry_run": dry_run,
            "char_count": len(md),
            "has_empty_placeholder": "Missing data — manual review required." in md,
        }
        if not dry_run:
            path = out_base / f"{ticker}_research_dossier_{_timestamp()}.md"
            path.write_text(md, encoding="utf-8")
            entry["path"] = str(path)
        results.append(entry)
        if limit and len(results) >= limit:
            break

    return {
        "dry_run": dry_run,
        "total": len(results),
        "dossiers": results,
        "handles": handles_payload.get("handles"),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def build_research_dossiers_from_latest(
    *,
    limit: Optional[int] = None,
    dry_run: bool = True,
) -> Dict[str, Any]:
    json_path = find_latest_research_board_json()
    if not json_path:
        return {"dry_run": dry_run, "total": 0, "dossiers": [], "error": "no research board json"}
    records = load_records_from_full_json(json_path)
    payload = build_research_dossiers(records, limit=limit, dry_run=dry_run)
    payload["source_path"] = str(json_path)
    return payload


def format_dossiers_console(payload: Dict[str, Any]) -> str:
    lines = [f"\nRESEARCH DOSSIERS ({'dry-run' if payload.get('dry_run') else 'written'})"]
    for d in payload.get("dossiers") or []:
        lines.append(f"  · {d.get('ticker')}: {d.get('char_count', 0)} chars")
    return "\n".join(lines)
