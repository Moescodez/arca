"""Top 5 promotion path diagnostics — shows gates and next steps per ticker."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.settings import MIN_RR

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

_GATE_HINTS: Dict[str, str] = {
    "classification_avoid": "Improve desk classification (fundamentals, backtest, technical consensus)",
    "BAD_RISK": f"Structure R/R ≥ {MIN_RR} with acceptable invalidation distance",
    "backtest_INSUFFICIENT": "Run refresh-pattern-backtests and accumulate sample size",
    "backtest_AVOID": "Backtest edge AVOID — pattern not historically dependable",
    "missing_target": "build-risk-plans — no structural target above/below price",
    "missing_invalidation": "build-risk-plans — no structural invalidation level",
    "missing_rr": "Target + invalidation present but R/R not computable",
    "risk_plan_watchlist_only": "Actionable long/short bias + promotable R/R required",
    "risk_plan_diagnostic_only": "Classification Avoid limits plan to diagnostic_only",
    "risk_plan_unavailable": "No directional bias — need long/short or clear structure",
}


def _resolve_tickers(tickers: Optional[List[str]], *, latest: bool) -> List[str]:
    if tickers:
        return [t.upper().strip() for t in tickers if t.strip()]
    if latest:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        return [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")][:20]
    return []


def _next_steps(blocks: List[str], row: Dict[str, Any]) -> List[str]:
    steps: List[str] = []
    seen: set[str] = set()
    for b in blocks:
        hint = _GATE_HINTS.get(b)
        if hint and hint not in seen:
            steps.append(hint)
            seen.add(hint)
    if not row.get("top5_qualified") and "classification_avoid" in blocks:
        steps.append("Re-run full-cycle after fundamentals/catalyst refresh")
    if row.get("risk_plan_type") == "watchlist_only":
        steps.append(f"Set trade_bias long/short when desk confirms direction (MIN_RR={MIN_RR})")
    improve = row.get("what_would_improve")
    if improve and improve not in steps:
        steps.append(str(improve))
    return steps[:6]


def diagnose_promotion_for_record(record: Dict[str, Any], *, cached_only: bool = False) -> Dict[str, Any]:
    from src.opportunity.backtest_first_ranker import evaluate_candidate
    from src.research.build_risk_plans import merge_risk_plan_into_record, normalize_scan_record

    rec = normalize_scan_record(merge_risk_plan_into_record(dict(record)))
    score, trade_ready, watchlist_only, hard_blocks, warnings, row = evaluate_candidate(rec, cached_only=True) if cached_only else evaluate_candidate(rec)
    top5_blocks = list(row.get("top5_block_reasons") or [])
    steps = _next_steps(top5_blocks, row)
    return {
        "ticker": rec.get("ticker"),
        "top5_qualified": row.get("top5_qualified"),
        "trade_ready": trade_ready,
        "watchlist_only": watchlist_only,
        "research_classification": row.get("research_classification"),
        "trade_bias": rec.get("trade_bias"),
        "risk_plan_type": row.get("risk_plan_type") or rec.get("risk_plan_type"),
        "estimated_rr": row.get("estimated_RR") or rec.get("estimated_rr"),
        "backtest_edge_label": row.get("backtest_edge_label"),
        "risk_label": row.get("risk_label"),
        "hard_blocks": hard_blocks,
        "top5_blocks": top5_blocks,
        "gate_warnings": warnings,
        "next_steps": steps,
        "rank_score": score,
    }


def run_diagnose_promotion_path(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed

    syms = _resolve_tickers(tickers, latest=latest)
    records, source, generated_at = load_latest_research_records()
    records = enrich_records_if_needed(list(records))
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}

    results = [diagnose_promotion_for_record(by_ticker.get(t, {"ticker": t})) for t in syms]
    qualified = sum(1 for r in results if r.get("top5_qualified"))

    payload = {
        "title": "Top 5 Promotion Path Diagnostics",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "tickers": syms,
        "top5_qualified_count": qualified,
        "results": results,
        "summary": f"{qualified}/{len(results)} tickers pass all Top 5 gates",
    }
    paths = write_promotion_path_report(payload)
    payload["report_paths"] = paths
    return payload


def write_promotion_path_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"promotion_path_{ts}.json"
    md_path = REPORTS / f"promotion_path_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [f"# {payload.get('title')}", "", payload.get("summary", ""), ""]
    for r in payload.get("results") or []:
        mark = "✅" if r.get("top5_qualified") else "⏳"
        lines.extend(
            [
                f"## {mark} {r.get('ticker')}",
                f"- Classification: {r.get('research_classification')}",
                f"- Bias: {r.get('trade_bias')} · Plan: {r.get('risk_plan_type')} · R/R: {r.get('estimated_rr')}",
                f"- Backtest: {r.get('backtest_edge_label')} · Risk: {r.get('risk_label')}",
                f"- Top 5 blocks: {', '.join(r.get('top5_blocks') or []) or 'none'}",
                "- Next steps:",
            ]
        )
        for step in r.get("next_steps") or []:
            lines.append(f"  - {step}")
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
