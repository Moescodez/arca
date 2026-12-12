"""RISKPLAN1-DEEP — batch risk plan summary report."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def run_risk_plan_report(
    tickers: Optional[List[str]] = None,
    *,
    latest: bool = False,
    rebuild: bool = False,
) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.research.build_risk_plans import build_risk_plans, merge_risk_plan_into_record
    from src.research.diagnose_risk_plan import _resolve_tickers
    from src.research.risk_plan_engine import diagnose_risk_plan_for_record

    syms = _resolve_tickers(tickers, latest=latest)
    records, source, generated_at = load_latest_research_records()
    records = enrich_records_if_needed(list(records))

    if rebuild and syms:
        build_risk_plans(syms, recompute=True, enrich=False)
        records, source, generated_at = load_latest_research_records()
        records = enrich_records_if_needed(list(records))

    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}
    rows = []
    promotable = 0
    watchlist = 0
    no_plan = 0

    for sym in syms:
        rec = merge_risk_plan_into_record(by_ticker.get(sym, {"ticker": sym}))
        diag = diagnose_risk_plan_for_record(rec)
        rp = rec.get("risk_plan") or {}
        plan_type = diag.get("risk_plan_type") or rp.get("risk_plan_type")
        if plan_type == "promotable":
            promotable += 1
        elif plan_type in ("watchlist_only", "diagnostic_only"):
            watchlist += 1
        else:
            no_plan += 1
        rows.append({**diag, "persisted_plan_type": rp.get("risk_plan_type"), "block_reasons": rp.get("block_reasons") or diag.get("block_reasons") or []})

    payload = {
        "title": "ThesisIQ Risk Plan Report (RISKPLAN1-DEEP)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "research_generated_at": generated_at,
        "tickers": syms,
        "promotable_count": promotable,
        "watchlist_count": watchlist,
        "no_valid_plan_count": no_plan,
        "results": rows,
        "summary": f"{promotable} promotable · {watchlist} watchlist/diagnostic · {no_plan} no valid plan",
        "research_only": True,
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"risk_plan_report_{ts}.json"
    md_path = REPORTS / f"risk_plan_report_{ts}.md"
    latest = REPORTS / "risk_plan_report_latest.json"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    latest.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload.get('title')}",
        "",
        payload.get("summary", ""),
        "",
        f"**Promotable:** {payload.get('promotable_count')} · **Watchlist/diagnostic:** {payload.get('watchlist_count')} · **No valid plan:** {payload.get('no_valid_plan_count')}",
        "",
    ]
    for r in payload.get("results") or []:
        blocks = ", ".join(r.get("block_reasons") or []) or "—"
        lines.extend(
            [
                f"## {r.get('ticker')}",
                f"- Type: {r.get('risk_plan_type')} · Label: {r.get('risk_label')}",
                f"- Target: {r.get('selected_target')} ({r.get('target_source', '—')})",
                f"- Invalidation: {r.get('selected_invalidation')} ({r.get('invalidation_source', '—')})",
                f"- R/R: {r.get('estimated_rr')} · Structure confidence: {r.get('structure_confidence', '—')}",
                f"- Blockers: {blocks}",
                f"- Next: `{r.get('next_research_action') or r.get('next_command')}`",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "latest": str(latest)}


def format_risk_plan_report_console(payload: Dict[str, Any]) -> str:
    lines = ["", f"📊 {payload.get('summary')}"]
    for r in payload.get("results") or []:
        mark = "✅" if r.get("risk_plan_type") == "promotable" else "⚠️"
        blocks = ", ".join((r.get("block_reasons") or [])[:3]) or "—"
        lines.append(
            f"  {mark} {r.get('ticker')}: {r.get('risk_plan_type')} · R/R {r.get('estimated_rr')} · {blocks}"
        )
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        lines.append(f"  📄 {paths['markdown']}")
    return "\n".join(lines)
