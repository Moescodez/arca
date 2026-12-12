"""DATAFILL1 — baseline capture before enrichment."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.data.datafill.report_utils import write_report


def capture_datafill_baseline() -> Dict[str, Any]:
    """Capture current DATA EDGE, source health, coverage gaps, blocked reasons."""
    from src.data.data_coverage_audit import run_data_coverage_audit
    from src.data.fetch_gap_planner import run_fetch_gap_plan
    from src.data.source_health_check import run_source_health_check
    from src.data.data_edge_verification import run_verify_data_edge
    from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest
    from configs.data_source_capabilities import capability_summary

    health = run_source_health_check()
    coverage = run_data_coverage_audit(latest=True, top=15)
    gap = run_fetch_gap_plan(latest=True, top=15)
    edge = run_verify_data_edge(latest=True)
    ranking = rank_top_candidates_from_latest(top_n=5)

    blocked_reasons: Dict[str, int] = {}
    for b in ranking.get("blocked_candidates") or []:
        for reason in b.get("block_reasons") or []:
            blocked_reasons[reason] = blocked_reasons.get(reason, 0) + 1

    missing_by_desk: Dict[str, int] = {}
    for p in gap.get("plans") or []:
        desk = str(p.get("analyst_desk") or "unknown")
        missing_by_desk[desk] = missing_by_desk.get(desk, 0) + 1

    payload = {
        "title": "DATAFILL1 Baseline",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branch": "cursor/datafill1-real-data-coverage",
        "data_edge_verdict": edge.get("DATA_EDGE_VERIFIED"),
        "source_health_status": health.get("overall_status"),
        "coverage_tickers": len(coverage.get("tickers") or []),
        "gap_actions": len(gap.get("plans") or []),
        "top_blocked_reasons": sorted(blocked_reasons.items(), key=lambda x: -x[1])[:15],
        "missing_fields_by_desk": missing_by_desk,
        "source_capabilities": capability_summary(),
        "top5_qualified_count": len(ranking.get("candidates") or []),
        "top5_blocked_count": len(ranking.get("blocked_candidates") or []),
        "defensive_mode": ranking.get("defensive_mode"),
    }

    md = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**DATA EDGE Verdict:** {payload['data_edge_verdict']}",
        f"**Source Health:** {payload['source_health_status']}",
        "",
        "## Top Blocked Reasons",
    ]
    for reason, count in payload["top_blocked_reasons"]:
        md.append(f"- {reason}: {count}")
    md.extend(["", "## Missing Fields by Desk"])
    for desk, count in sorted(payload["missing_fields_by_desk"].items(), key=lambda x: -x[1]):
        md.append(f"- {desk}: {count}")

    paths = write_report("datafill1_baseline", payload, md_lines=md)
    payload["report_paths"] = paths
    return payload
