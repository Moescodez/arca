"""Phase L3.2 — Compact console output for opportunity scans."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.opportunity_universes import CONSOLE_CATEGORY_ORDER
from configs.research_labels import (
    CONSOLE_SECTION_HEADERS,
    display_blocked_reason,
    display_risk_gate,
    display_tier,
    display_tier_headline_prefix,
)
from src.opportunity.grouping import _format_tier_headline, _has_research_board, _summary_row
from src.opportunity.research_board import format_research_board_compact_line
from src.strategy.catalyst_evidence import format_catalyst_compact_console
from src.strategy.fundamentals_evidence import format_fundamentals_compact_console
from src.strategy.technical_evidence import format_technical_compact_console


def _classification(row: Dict[str, Any]) -> str:
    board = (row.get("analyst_reports") or {}).get("research_board") or row.get(
        "research_board_summary"
    ) or {}
    if isinstance(board, dict):
        return board.get("research_classification") or row.get("research_classification") or "Unclassified"
    return row.get("research_classification") or "Unclassified"


def _short_category_reason(row: Dict[str, Any]) -> str:
    board = row.get("research_board_summary") or (row.get("analyst_reports") or {}).get(
        "research_board"
    ) or {}
    risks = board.get("key_risks") if isinstance(board, dict) else None
    if risks:
        return str(risks[0])[:60]
    if row.get("blocked_reason_summary"):
        return display_blocked_reason(row["blocked_reason_summary"])[:60]
    if row.get("watchlist_note"):
        return str(row["watchlist_note"])[:60]
    if row.get("historical_dependability_label") == "AVOID":
        return "weak historical pattern evidence"
    return "see ranked summary above"


def format_ticker_ranked_compact(row: Dict[str, Any]) -> List[str]:
    """Compact main-section block: one ticker, desk labels, 1-line board."""
    ticker = row.get("ticker", "?")
    rank = row.get("opportunity_rank", "?")
    gate = display_risk_gate(bool(row.get("trade_allowed")))
    classification = _classification(row)
    bt = row.get("historical_dependability_label") or "—"
    opts = row.get("options_label") or "—"
    fund_line = format_fundamentals_compact_console(row)
    tech_line = format_technical_compact_console(row)
    catalyst_line = format_catalyst_compact_console(row)

    lines = [
        f"  #{rank} {ticker} | {classification}",
        f"      {tech_line}",
        f"      {catalyst_line}",
        (
            f"      Risk gate {gate} | Backtest: {bt} | Options: {opts}"
        ),
        f"      {fund_line}",
    ]
    try:
        from src.data.data_source_compact import format_data_source_compact_line

        lines.append(format_data_source_compact_line(row))
    except Exception:
        pass
    board_line = format_research_board_compact_line(row)
    if board_line:
        lines.append(board_line)
    board = (row.get("analyst_reports") or {}).get("research_board") or row.get(
        "research_board_summary"
    ) or {}
    if isinstance(board, dict):
        questions = board.get("questions_to_answer_before_deciding") or []
        for q in questions[:2]:
            lines.append(f"      Q: {str(q)[:72]}")
        if board.get("research_classification") == "High-Quality Candidate":
            lines.append("      Manual review required before any decision.")
    return lines


def format_category_compact_line(row: Dict[str, Any]) -> str:
    """Single index line for tier/category sections (no full board repeat)."""
    ticker = row.get("ticker", "?")
    score = row.get("opportunity_score")
    score_txt = f"{score:.0f}" if score is not None else "N/A"
    rank = row.get("opportunity_rank")
    rank_txt = f"#{rank} " if rank is not None else ""
    return (
        f"  {rank_txt}{ticker} | {_classification(row)} | score={score_txt} | "
        f"{_short_category_reason(row)}"
    )


def format_grouped_console_compact(
    grouped_payload: Dict[str, Any],
    ranked: List[Dict[str, Any]],
) -> str:
    """Compact default console: each ticker once in ranked section; categories are index-only."""
    header = CONSOLE_SECTION_HEADERS.get("OPPORTUNITY_TIERS", "RESEARCH BOARD TIERS")
    lines: List[str] = ["", "=" * 60, f"{header} (compact)", "=" * 60]
    lines.extend(_format_tier_headline(grouped_payload))

    lines.extend(["", "=" * 60, "RANKED RESEARCH BOARD SUMMARY", "=" * 60])
    seen: set[str] = set()
    rows: List[Dict[str, Any]] = []
    for rec in sorted(ranked, key=lambda r: (r.get("opportunity_rank") or 9999)):
        ticker = (rec.get("ticker") or "").upper()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        rows.append(_summary_row(rec))

    if not rows:
        lines.append("  (no ranked records)")
    for row in rows:
        lines.extend(format_ticker_ranked_compact(row))

    lines.extend(["", "=" * 60, "CATEGORY INDEX", "=" * 60])
    lines.append("  (detail above — categories list classification + score + short reason)")
    grouped = grouped_payload.get("grouped_opportunities") or {}

    for cat in CONSOLE_CATEGORY_ORDER:
        cat_rows = grouped.get(cat) or []
        if not cat_rows:
            continue
        lines.extend(["", f"── {display_tier(cat)} ({len(cat_rows)}) ──"])
        for row in cat_rows[:12]:
            lines.append(format_category_compact_line(row))

    lines.append("=" * 60)
    lines.append("  Tip: add --verbose for full desk-by-desk Research Board blocks.")
    lines.append("=" * 60)
    return "\n".join(lines)
