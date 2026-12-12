"""Merge cache enrichment + risk plans into persisted research board JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


def _load_board_records(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("records") or [])


def sync_research_board(
    tickers: Optional[Sequence[str]] = None,
    *,
    board_path: Optional[str | Path] = None,
    rebuild_risk_plans: bool = True,
    rebuild_desks: bool = False,
    enrich: bool = True,
) -> Dict[str, Any]:
    """
    Load research board JSON, apply cache enrichment and optional risk plans, write back.
    When board_path is given, reads that file (not stale latest pointer).
    """
    from src.app.research_dashboard import load_latest_research_records
    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
    from src.opportunity.research_board_export import merge_records_into_board_file
    from src.research.build_risk_plans import build_risk_plans, merge_risk_plan_into_record, normalize_scan_record

    path = Path(board_path) if board_path else None
    if path is None or not path.exists():
        records, source, _ = load_latest_research_records()
        path = Path(source) if source else None
    else:
        records = _load_board_records(path)

    if not records:
        return {"status": "error", "error": "no research records found"}
    if path is None or not path.exists():
        return {"status": "error", "error": "research board JSON path missing"}

    syms = [str(t).upper() for t in tickers] if tickers else [
        str(r.get("ticker") or "").upper() for r in records if r.get("ticker")
    ]

    working = [dict(r) for r in records if str(r.get("ticker", "")).upper() in syms or not tickers]
    if enrich:
        working = enrich_records_if_needed(working)

    if rebuild_desks:
        from src.data.datafill.enrichment_bridge import rebuild_analyst_pipeline

        working = rebuild_analyst_pipeline(working)

    if rebuild_risk_plans:
        rp = build_risk_plans(syms, enrich=False)
        rp_by = {str(r.get("ticker", "")).upper(): r for r in rp.get("records") or []}
        merged: List[Dict[str, Any]] = []
        for rec in working:
            sym = str(rec.get("ticker", "")).upper()
            if sym in rp_by:
                rp_rec = rp_by[sym]
                if rp_rec.get("risk_plan"):
                    rec = {**rec, "risk_plan": rp_rec["risk_plan"]}
                rec = normalize_scan_record(merge_risk_plan_into_record(rec))
            merged.append(rec)
        working = merged
    else:
        working = [normalize_scan_record(merge_risk_plan_into_record(r)) for r in working]

    out_path = merge_records_into_board_file(path, working)
    with_rr = sum(1 for r in working if r.get("estimated_rr") is not None)
    return {
        "status": "ok",
        "board_path": out_path,
        "tickers_synced": len(working),
        "with_rr": with_rr,
        "risk_plan_rebuilt": rebuild_risk_plans,
        "desks_rebuilt": rebuild_desks,
    }
