"""
Phase V3C — PLTR vs driver universe context (no PLTR score changes).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from src.app.watchlist_loader import load_universe_records
from src.opportunity.pltr_driver_summary import build_pltr_driver_summary, format_pltr_driver_console

ROOT = Path(__file__).resolve().parents[2]


def _find_pltr_record() -> Optional[Dict[str, Any]]:
    from src.app.deep_dive import _find_ticker_record

    rec, _ = _find_ticker_record("PLTR")
    return rec


def build_pltr_context_payload() -> Dict[str, Any]:
    pltr_rec = _find_pltr_record()
    driver_recs, driver_source = load_universe_records("pltr_drivers")
    driver_summary = build_pltr_driver_summary(driver_recs) if driver_recs else None

    questions = []
    if not pltr_rec:
        questions.append("Run scan-universe custom --tickers PLTR for PLTR baseline.")
    if not driver_recs:
        questions.append("Run scan-universe pltr_drivers for ecosystem context.")

    alignment = "Unknown"
    if pltr_rec and driver_summary:
        pltr_conf = float(pltr_rec.get("research_board_confidence_score") or 0)
        group_avgs = [
            float(d["average_context_score"])
            for d in driver_summary.get("group_details") or []
            if d.get("average_context_score") is not None
        ]
        driver_avg = sum(group_avgs) / len(group_avgs) if group_avgs else None
        if driver_avg is not None:
            diff = pltr_conf - driver_avg
            if diff >= 10:
                alignment = "PLTR research confidence above driver average — diverging stronger"
            elif diff <= -10:
                alignment = "PLTR research confidence below driver average — lagging drivers"
            else:
                alignment = "PLTR aligned with driver universe context"

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "pltr_record": {
            "ticker": "PLTR",
            "research_classification": (pltr_rec or {}).get("research_classification"),
            "fundamentals_label": (pltr_rec or {}).get("company_evaluation_label"),
            "technical_grade": (pltr_rec or {}).get("setup_label"),
            "catalyst_label": (pltr_rec or {}).get("catalyst_type"),
            "confidence": (pltr_rec or {}).get("research_board_confidence_label"),
        }
        if pltr_rec
        else None,
        "driver_source": driver_source,
        "driver_summary": driver_summary,
        "alignment_note": alignment,
        "manual_questions": questions
        + [
            "Are PLTR catalysts supported by cloud/defense driver strength?",
            "Does PLTR risk gate match driver universe risk profile?",
            "Are Quartr notes available for PLTR and key drivers?",
        ],
    }


def format_pltr_context_console(payload: Dict[str, Any]) -> str:
    lines = ["", "PLTR ECOSYSTEM CONTEXT (research only)", "=" * 50]
    pltr = payload.get("pltr_record")
    if pltr:
        lines.append(
            f"PLTR classification: {pltr.get('research_classification') or 'n/a'} | "
            f"Confidence: {pltr.get('confidence') or 'n/a'}"
        )
    else:
        lines.append("PLTR: no recent scan — run scan-universe custom --tickers PLTR")
    if payload.get("driver_summary"):
        lines.append("")
        lines.append(format_pltr_driver_console(payload["driver_summary"]))
    else:
        lines.append("\nDriver universe: no pltr_drivers scan found.")
    lines.append(f"\nAlignment: {payload.get('alignment_note')}")
    lines.append("\nManual questions:")
    for q in payload.get("manual_questions") or []:
        lines.append(f"  · {q}")
    return "\n".join(lines)
