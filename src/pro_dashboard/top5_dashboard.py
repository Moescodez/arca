"""
PD1D — Top 5 Research Candidates dashboard export (research-only).
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest
from src.reports.source_handles import build_source_handles

EXPORT_PREFIX = "top5_research_candidates"
RESEARCH_DISCLAIMER = (
    "Research only — not financial advice. No automatic execution. "
    "Manual contract review required for all options candidates."
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _csv_columns() -> List[str]:
    return [
        "rank",
        "ticker",
        "trade_ready",
        "watchlist_only",
        "rank_score",
        "current_price",
        "target_price",
        "target_source",
        "distance_to_target_pct",
        "invalidation_price",
        "invalidation_distance_pct",
        "estimated_RR",
        "setup_grade",
        "technical_bias",
        "research_classification",
        "backtest_edge_label",
        "backtest_sample_size",
        "backtest_win_rate",
        "false_breakout_rate",
        "risk_label",
        "source_confidence_score",
        "source_agreement_status",
        "fundamentals_label",
        "catalyst_label",
        "options_realism_label",
        "candidate_options_structure",
        "manual_contract_review_required",
        "why_ranked",
        "what_would_improve",
        "what_would_invalidate",
        "research_page_handle",
        "projection_confidence",
        "analyst_audit_status",
    ]


def format_top5_markdown(payload: Dict[str, Any], handles: Optional[Dict[str, Any]] = None) -> str:
    lines = [
        "# Top 5 Research Candidates",
        "",
        RESEARCH_DISCLAIMER,
        "",
        f"Generated: {payload.get('generated_at', '')}",
        f"Source: {payload.get('source_path', 'n/a')}",
        "",
    ]
    candidates = payload.get("candidates") or []
    blocked = payload.get("blocked_candidates") or []

    if not candidates:
        lines.append(
            payload.get("no_candidates_message")
            or "No Top 5 research candidates passed the evidence gate. System is correctly defensive."
        )
        lines.append("")
    else:
        for c in candidates:
            lines.extend(_format_qualified_candidate(c))

    if blocked:
        lines.extend(["", "## Blocked / Watchlist Only Candidates", ""])
        for b in blocked:
            lines.extend(_format_blocked_candidate(b))

    if handles:
        lines.append("## Source Handles")
        for handle, path in (handles.get("handles") or {}).items():
            lines.append(f"- {handle}: {path or 'missing'}")
    return "\n".join(lines)


def _format_qualified_candidate(c: Dict[str, Any]) -> List[str]:
    return [
        f"## {c.get('rank')}. {c.get('ticker')} — Research Candidate",
        "",
        f"**Classification:** {c.get('research_classification', '—')} | "
        f"**Audit:** {c.get('analyst_audit_status', '—')} | "
        f"**Trade-ready:** {'Yes' if c.get('trade_ready') else 'No — watchlist only'}",
        "",
        "### Price vs Estimated Target",
        f"- Current: {c.get('current_price', '—')}",
        f"- Estimated target: {c.get('target_price', '—')} ({c.get('target_source', 'missing')})",
        f"- Distance: {c.get('distance_to_target_pct', '—')}%",
        f"- Projection confidence: {c.get('projection_confidence', '—')}",
        "",
        "### Risk / Invalidation",
        f"- Risk label: {c.get('risk_label', '—')}",
        f"- Invalidation: {c.get('invalidation_price', '—')} ({c.get('invalidation_distance_pct', '—')}% away)",
        f"- Estimated R/R: {c.get('estimated_RR', '—')}",
        "",
        "### Backtest Evidence",
        f"- Edge: {c.get('backtest_edge_label', '—')}",
        f"- Sample: {c.get('backtest_sample_size', '—')} | Win rate: {c.get('backtest_win_rate', '—')}",
        f"- False breakout rate: {c.get('false_breakout_rate', '—')}",
        "",
        "### Desk Summary",
        f"- Technical: {c.get('setup_grade', '—')} {c.get('technical_bias', '')}",
        f"- Fundamentals: {c.get('fundamentals_label', '—')}",
        f"- Catalyst: {c.get('catalyst_label', '—')}",
        "",
        "### Options Realism",
        f"- Label: {c.get('options_realism_label', '—')}",
        f"- Manual contract review: {'Required' if c.get('manual_contract_review_required') else 'N/A'}",
        f"- Candidate structure: {c.get('candidate_options_structure', '—')}",
        "",
        "### Why Ranked",
        c.get("why_ranked", "—"),
        "",
        "### What Would Improve",
        c.get("what_would_improve", "—"),
        "",
        "### What Would Invalidate",
        c.get("what_would_invalidate", "—"),
        "",
        f"**Dossier handle:** {c.get('research_page_handle', '—')}",
        "",
        "---",
        "",
    ]


def _format_blocked_candidate(b: Dict[str, Any]) -> List[str]:
    missing = []
    if b.get("missing_target"):
        missing.append("target")
    if b.get("missing_invalidation"):
        missing.append("invalidation")
    if b.get("missing_rr"):
        missing.append("R/R")
    missing_txt = ", ".join(missing) if missing else "none"
    reasons = ", ".join(b.get("block_reasons") or []) or "evidence gate"
    return [
        f"### {b.get('ticker')} — Watchlist Only / Blocked",
        "",
        f"**Classification:** {b.get('classification', '—')} | "
        f"**Risk label:** {b.get('risk_label', '—')} | "
        f"**Backtest edge:** {b.get('backtest_edge_label', '—')}",
        f"- Missing: {missing_txt}",
        f"- Block reasons: {reasons}",
        f"- What would improve: {b.get('what_would_improve', '—')}",
        "",
    ]


def write_top5_dashboard(
    *,
    top_n: int = 5,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    out_dir = output_dir or (_repo_root() / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = _timestamp()

    ranking = rank_top_candidates_from_latest(top_n=top_n)
    handles = build_source_handles()
    handles["handles"]["@Top5Dashboard"] = f"reports/{EXPORT_PREFIX}_{ts}.md"

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "top_n": top_n,
        "source_path": ranking.get("source_path"),
        "total_evaluated": ranking.get("total_evaluated"),
        "defensive_mode": ranking.get("defensive_mode"),
        "candidates": ranking.get("candidates") or [],
        "blocked_candidates": ranking.get("blocked_candidates") or [],
        "no_candidates_message": ranking.get("no_candidates_message"),
        "source_handles": handles.get("handles"),
        "research_only_note": RESEARCH_DISCLAIMER,
    }

    json_path = out_dir / f"{EXPORT_PREFIX}_{ts}.json"
    md_path = out_dir / f"{EXPORT_PREFIX}_{ts}.md"
    csv_path = out_dir / f"{EXPORT_PREFIX}_{ts}.csv"

    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_top5_markdown(payload, handles), encoding="utf-8")

    cols = _csv_columns()
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for c in payload["candidates"]:
            writer.writerow(c)

    payload["json_path"] = str(json_path)
    payload["md_path"] = str(md_path)
    payload["csv_path"] = str(csv_path)
    return payload


def format_top5_console(payload: Dict[str, Any]) -> str:
    lines = ["\nTOP 5 RESEARCH CANDIDATES", "=" * 40, RESEARCH_DISCLAIMER, ""]
    candidates = payload.get("candidates") or []
    if not candidates:
        lines.append(payload.get("no_candidates_message") or "No qualifying candidates.")
        return "\n".join(lines)
    for c in candidates:
        ready = "trade-ready" if c.get("trade_ready") else "watchlist only"
        lines.append(
            f"  {c.get('rank')}. {c.get('ticker')} [{ready}] "
            f"R/R={c.get('estimated_RR', '—')} backtest={c.get('backtest_edge_label', '—')} "
            f"risk={c.get('risk_label', '—')}"
        )
    lines.append(f"\nReport: {payload.get('md_path', '')}")
    return "\n".join(lines)
