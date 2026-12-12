"""RISKPLAN1-DEEP — diagnose-risk-plan CLI reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _resolve_tickers(tickers: Optional[List[str]], *, latest: bool) -> List[str]:
    if tickers:
        return [t.upper().strip() for t in tickers if t.strip()]
    if latest:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        return [str(r.get("ticker") or "").upper() for r in records if r.get("ticker")][:20]
    return []


def run_diagnose_risk_plan(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.research.risk_plan_engine import diagnose_risk_plan_for_record

    syms = _resolve_tickers(tickers, latest=latest)
    records, source, generated_at = load_latest_research_records()
    records = enrich_records_if_needed(list(records))
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}

    results = [diagnose_risk_plan_for_record(by_ticker.get(t, {"ticker": t})) for t in syms]
    with_plan = sum(1 for r in results if r.get("selected_target") and r.get("selected_invalidation"))

    payload = {
        "title": "Risk Plan Diagnostics (RISKPLAN1-DEEP)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "tickers": syms,
        "with_valid_plan": with_plan,
        "results": results,
        "summary": f"{with_plan}/{len(results)} tickers with target + invalidation selected",
    }
    paths = write_diagnose_risk_plan_report(payload)
    payload["report_paths"] = paths
    return payload


def write_diagnose_risk_plan_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"risk_plan_diagnostics_{ts}.json"
    md_path = REPORTS / f"risk_plan_diagnostics_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", payload.get("summary", ""), ""]
    for r in payload.get("results") or []:
        lines.extend(
            [
                f"## {r.get('ticker')}",
                f"- Bias: {r.get('bias')} → effective {r.get('effective_bias')}",
                f"- Data: {r.get('price_data_status')}",
                f"- Target: {r.get('selected_target')} · Invalidation: {r.get('selected_invalidation')}",
        f"- R/R: {r.get('estimated_rr')} · Label: {r.get('risk_label')} · Type: {r.get('risk_plan_type')}",
        f"- Structure confidence: {r.get('structure_confidence') or '—'} · Volume: {r.get('volume_confirmation') or '—'}",
        f"- Blockers: {', '.join(r.get('block_reasons') or []) or '—'}",
        f"- Reason if missing: {r.get('unavailable_reason') or '—'}",
                f"- Analyst target (not used): {r.get('analyst_target')}",
                f"- Next: `{r.get('next_command')}`",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
